package main

import (
	"container/heap"
	"context"
	"encoding/json"
	"errors"
	"hash/maphash"
	"io"
	"math/rand/v2"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	deliveryWidth   = 4
	scanBatch       = 256
	hintCapacity    = 512
	retryCapacity   = 4096
	deliveryMissing = -1
)

var liveReceipts atomic.Pointer[deliveryQueue]

// 同一回执扫描必须等到改名、目录同步和队列计数一起结束。固定分片只协调本机文件提交。
var publishing [64]sync.Mutex
var publicationSeed = maphash.MakeSeed()

func publicationLock(path string) *sync.Mutex {
	return &publishing[maphash.String(publicationSeed, path)%uint64(len(publishing))]
}

var backlog, conflicts, inProgress, isolated, oldestReady atomic.Int64
var deferredHints, scans, retryDepth atomic.Int64

// 统计盘点在锁外进行，期间有文件提交就保留事务增量，避免用过时的盘点覆盖实时准入。
var inventory struct {
	sync.Mutex
	version uint64
}

func trackStarted(delta int64) {
	if liveReceipts.Load() == nil {
		return
	}
	inventory.Lock()
	defer inventory.Unlock()
	inventory.version++
	inProgress.Add(delta)
}

func receiptAge() int64 {
	if since := oldestReady.Load(); since > 0 {
		return max(0, time.Now().Unix()-since)
	}
	return 0
}

// 只遍历常规文件。按目录顺序分批读取，启动和兜底扫盘均不对整个目录排序或缓存。
func walkEvents(visit func(string) error) error {
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	for {
		entries, err := d.ReadDir(scanBatch)
		for _, entry := range entries {
			if entry.Type().IsRegular() {
				if e := visit(entry.Name()); e != nil {
					return e
				}
			}
		}
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
	}
}

// 启动时没有生产者。目录改名可能移动迭代位置，最后一遍必须没有迁移，才能开始接受请求。
func recoverEvents() error {
	for {
		var changed bool
		var pending, quarantine int64
		err := walkEvents(func(name string) error {
			ext := filepath.Ext(name)
			id := strings.TrimSuffix(name, ext)
			switch ext {
			case ".reserving":
				changed = true
				return queueEvent(id, ext, ".cancel")
			case ".started":
				b, e := os.ReadFile(filepath.Join(dir, name))
				if e != nil {
					return e
				}
				var event Event
				if json.Unmarshal(b, &event) != nil || event.ID != id {
					return errors.New("损坏的请求记录")
				}
				// 已开始文件在出站前就有 UNKNOWN，若终态已原子覆盖则沿用终态。
				changed = true
				return queueEvent(id, ext, ".ready")
			case ".ready", ".cancel":
				pending++
			case ".invalid", ".conflict":
				quarantine++
			}
			return nil
		})
		if err != nil {
			return err
		}
		if !changed {
			backlog.Store(pending)
			isolated.Store(quarantine)
			inProgress.Store(0)
			oldestReady.Store(0)
			return nil
		}
	}
}

type deliveryQueue struct {
	fresh   chan string
	waiting retryHeap
	// 活跃集合仅包含在途和退避中的事件，两个入口的重复唤醒不得并发发送。
	active   map[string]bool
	removed  int
	lastSync time.Time
}

func newDeliveryQueue() *deliveryQueue {
	return &deliveryQueue{fresh: make(chan string, hintCapacity), active: make(map[string]bool)}
}

func (q *deliveryQueue) enqueue(path string) {
	inventory.Lock()
	inventory.version++
	inProgress.Add(-1)
	if backlog.Add(1) == 1 {
		oldestReady.Store(time.Now().Unix())
	}
	inventory.Unlock()
	select {
	case q.fresh <- path:
	default:
		deferredHints.Add(1)
	}
}

// 扫描不能阻塞请求，也不能绕过执行器的容量。目录读失败不清空上一轮的积压数。
func reconcile(ctx context.Context, disk chan<- string) error {
	inventory.Lock()
	version := inventory.version
	inventory.Unlock()
	var pending, active, quarantine, oldest int64
	scans.Add(1)
	err := walkEvents(func(name string) error {
		switch filepath.Ext(name) {
		case ".started", ".reserving":
			active++
		case ".conflict", ".invalid":
			quarantine++
		case ".ready", ".cancel":
			path := filepath.Join(dir, name)
			lock := publicationLock(path)
			lock.Lock()
			info, e := os.Lstat(path)
			lock.Unlock()
			if errors.Is(e, os.ErrNotExist) {
				return nil
			}
			if e != nil {
				return e
			}
			if !info.Mode().IsRegular() {
				return nil
			}
			pending++
			if ts := info.ModTime().Unix(); oldest == 0 || ts < oldest {
				oldest = ts
				oldestReady.CompareAndSwap(0, ts)
			}
			select {
			case disk <- path:
			case <-ctx.Done():
				return ctx.Err()
			}
		}
		return nil
	})
	if err != nil {
		return err
	}
	inventory.Lock()
	defer inventory.Unlock()
	if version == inventory.version {
		backlog.Store(pending)
		isolated.Store(quarantine)
		inProgress.Store(active)
	}
	if backlog.Load() == 0 {
		oldestReady.Store(0)
	} else if oldest > 0 {
		oldestReady.Store(oldest)
	}
	return nil
}

func (q *deliveryQueue) run(ctx context.Context) {
	disk := make(chan string, scanBatch)
	done := make(chan struct{})
	go func() {
		defer close(done)
		defer close(disk)
		for ctx.Err() == nil {
			if err := reconcile(ctx, disk); err != nil && ctx.Err() == nil {
				storeErrors.Add(1)
			}
			select {
			case <-ctx.Done():
				return
			case <-time.After(backoff(15 * time.Second)):
			}
		}
	}()
	q.pump(ctx, q.fresh, disk)
	<-done
}

// 仅用于限流和调度，延时在上限的 75% 至 100% 之间，避免节点重连和批量重投同相位。
func backoff(limit time.Duration) time.Duration {
	return limit - time.Duration(rand.Int64N(int64(limit/4)+1))
}

type deliveryAttempt struct {
	path  string
	count int
	next  time.Time
}
type retryHeap []deliveryAttempt

func (h retryHeap) Len() int           { return len(h) }
func (h retryHeap) Less(i, j int) bool { return h[i].next.Before(h[j].next) }
func (h retryHeap) Swap(i, j int)      { h[i], h[j] = h[j], h[i] }
func (h *retryHeap) Push(v any)        { *h = append(*h, v.(deliveryAttempt)) }
func (h *retryHeap) Pop() any {
	n := len(*h) - 1
	v := (*h)[n]
	(*h)[n] = deliveryAttempt{}
	*h = (*h)[:n]
	return v
}

type deliveryResult struct {
	event  deliveryAttempt
	status int
}

// 单协程持有调度状态。四个在途名额独立完成。新回执、磁盘积压与已到期重试公平竞争。
func (q *deliveryQueue) pump(ctx context.Context, fresh, disk <-chan string) {
	results := make(chan deliveryResult, deliveryWidth)
	timer := time.NewTimer(time.Hour)
	defer timer.Stop()
	defer q.flushAcknowledgements()
	var paused time.Time
	running, failed := 0, 0
	done := ctx.Done()
	for running > 0 || fresh != nil || disk != nil {
		var event deliveryAttempt
		var wake <-chan time.Time
		hints, files := fresh, disk
		if running == deliveryWidth || (hints == nil && files == nil) {
			hints, files = nil, nil
		} else if pause := time.Until(paused); pause > 0 {
			hints, files = nil, nil
			timer.Reset(pause)
			wake = timer.C
		} else if len(q.waiting) > 0 {
			timer.Reset(max(0, time.Until(q.waiting[0].next)))
			wake = timer.C
		}
		select {
		case <-done:
			// 退出时等待在途响应，未派发的文件留给下次启动。
			fresh, disk, done = nil, nil, nil
			continue
		case path, ok := <-hints:
			if !ok {
				fresh = nil
				continue
			}
			event.path = path
		case path, ok := <-files:
			if !ok {
				disk = nil
				continue
			}
			event.path = path
		case <-wake:
			if time.Now().Before(paused) || len(q.waiting) == 0 || time.Now().Before(q.waiting[0].next) {
				continue
			}
			event = heap.Pop(&q.waiting).(deliveryAttempt)
			retryDepth.Store(int64(len(q.waiting)))
			delete(q.active, event.path)
		case result := <-results:
			running--
			if q.finishAttempt(result) {
				failed = 0
			} else {
				failed = min(16, failed+1)
				if result.status == 401 || result.status == 403 || failed >= deliveryWidth*2 {
					paused = time.Now().Add(backoff(time.Second << min(5, failed/deliveryWidth)))
				}
			}
			continue
		}
		if q.active[event.path] {
			continue
		}
		q.active[event.path] = true
		running++
		go func() { results <- deliveryResult{event, deliver(event.path)} }()
	}
}

func (q *deliveryQueue) finishAttempt(result deliveryResult) bool {
	event := result.event
	path := event.path
	delete(q.active, path)
	if result.status == deliveryMissing {
		return true
	}
	var err error
	quarantine := ""
	switch result.status {
	case 200:
		err = os.Remove(path)
	case 409:
		quarantine = ".conflict"
	case 400, 413, 422:
		quarantine = ".invalid"
	default:
		if len(q.waiting) < retryCapacity {
			event.count = min(6, event.count+1)
			event.next = time.Now().Add(backoff(time.Second << (event.count - 1)))
			heap.Push(&q.waiting, event)
			q.active[path] = true
			retryDepth.Store(int64(len(q.waiting)))
		} else {
			// 内存有界，超出部分仍由下一次扫盘唤醒。
			deferredHints.Add(1)
		}
		return false
	}
	if quarantine != "" {
		ext := filepath.Ext(path)
		err = moveEvent(strings.TrimSuffix(filepath.Base(path), ext), ext, ext+quarantine)
	}
	if err != nil {
		storeErrors.Add(1)
		return false
	}
	// 仅控制面已提交且能幂等重放的删除可以分组同步。新回执和隔离文件依然立即同步。
	q.removed++
	if quarantine != "" || q.removed >= scanBatch || backlog.Load() <= 1 || time.Since(q.lastSync) >= time.Second {
		q.flushAcknowledgements()
	}
	inventory.Lock()
	defer inventory.Unlock()
	inventory.version++
	if quarantine != "" {
		isolated.Add(1)
	}
	if result.status == 409 {
		conflicts.Add(1)
	}
	if backlog.Add(-1) <= 0 {
		oldestReady.Store(0)
	}
	return true
}

func (q *deliveryQueue) flushAcknowledgements() {
	if q.removed == 0 {
		return
	}
	if err := syncEvents(); err != nil {
		storeErrors.Add(1)
	}
	q.removed = 0
	q.lastSync = time.Now()
}
