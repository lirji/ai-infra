package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"sync/atomic"
	"testing"
	"time"
)

// 同步跑完一次真实扫描和发送，测试无需依赖后台定时器。
var testReceipts = newDeliveryQueue()

func replay() {
	disk := make(chan string, scanBatch)
	go func() {
		defer close(disk)
		if err := reconcile(context.Background(), disk); err != nil {
			panic(err)
		}
	}()
	testReceipts.pump(context.Background(), nil, disk)
}

func TestTransitionContract(t *testing.T) {
	resetDelivery(t)
	for _, pair := range [][2]string{{".started", ".cancel"}, {".cancel", ".ready"}, {".ready", ".started"}, {".reserving", ".ready"}} {
		if save(Event{ID: "event"}, pair[0]) != nil {
			t.Fatal("写入失败")
		}
		if moveEvent("event", pair[0], pair[1]) == nil {
			t.Fatal("允许非法迁移", pair)
		}
	}
}

// 出站阶段损坏时不能猜测成取消或成功。停止恢复并保留文件，由账本核对后再处理。
func TestBrokenDispatchIsNeverReclassified(t *testing.T) {
	resetDelivery(t)
	path := filepath.Join(dir, "out.started")
	for _, body := range []string{`{"id":"other","project":1}`, `{"id":"out","project":0}`, `{"id":`} {
		if err := os.WriteFile(path, []byte(body), 0600); err != nil {
			t.Fatal(err)
		}
		if err := recoverEvents(); err != errInvalidReceipt {
			t.Fatal(err)
		}
		got, err := os.ReadFile(path)
		if err != nil || string(got) != body {
			t.Fatal("应保留未知结果")
		}
	}
}

func TestMismatchedReceiptIsolation(t *testing.T) {
	resetDelivery(t)
	var calls atomic.Int64
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var got Event
		if err := json.NewDecoder(r.Body).Decode(&got); err != nil || got.ID != "ok" || got.Project != 1 || r.URL.Path != "/usage" {
			t.Error("坏文件进入控制面", r.URL.Path, got.ID)
		}
		calls.Add(1)
	}))
	defer srv.Close()
	control = srv.URL + "/"
	bad := map[string]string{
		"other.ready":      `{"id":"ok","project":1}`,
		"wrong.cancel":     `{"id":"ok","project":1}`,
		"zero.ready":       `{"id":"zero","project":0}`,
		"empty.ready":      `{}`,
		"unfinished.ready": `{"id":"unfinished",`,
		"oversized.ready":  `{"id":"oversized","project":1}` + fmt.Sprintf("%70000s", ""),
	}
	for file, body := range bad {
		if err := os.WriteFile(filepath.Join(dir, file), []byte(body), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if err := finish(Event{ID: "ok", Project: 1}); err != nil {
		t.Fatal(err)
	}
	if err := recoverEvents(); err != nil {
		t.Fatal(err)
	}
	replay()
	replay()
	if calls.Load() != 1 || backlog.Load() != 0 || isolated.Load() != int64(len(bad)) {
		t.Fatal(calls.Load(), backlog.Load(), isolated.Load())
	}
	for file, body := range bad {
		data, err := os.ReadFile(filepath.Join(dir, file+".invalid"))
		if err != nil || string(data) != body {
			t.Fatal("原始文件未保留", file, err)
		}
	}
}

func TestBoundedRetry(t *testing.T) {
	q := newDeliveryQueue()
	defer retryDepth.Store(0)
	for i := range retryCapacity + 10 {
		q.finishAttempt(deliveryResult{deliveryAttempt{path: strconv.Itoa(i)}, 503})
	}
	if len(q.waiting) != retryCapacity || len(q.active) != retryCapacity {
		t.Fatal("重试上限")
	}
	var different bool
	for range 100 {
		d := backoff(32 * time.Second)
		if d < 24*time.Second || d > 32*time.Second {
			t.Fatal(d)
		}
		different = different || d < 32*time.Second
	}
	if !different {
		t.Fatal("退避未加抖动")
	}
}

// 从真实文件读取并请求回环控制面。CI 跑溢出边界，全量模式再检查十万文件启动和清空。
func TestReceiptFlood(t *testing.T) {
	resetDelivery(t)
	t.Setenv("CONTROL_SERVICE_TOKEN", "test-only")
	n := hintCapacity + 33
	if os.Getenv("NEXUS_TEST_RECEIPT_LARGE") == "1" {
		n = 100000
	}
	received := make([]atomic.Int32, n+1)
	var unexpected atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var e Event
		if r.URL.Path != "/usage" || json.NewDecoder(r.Body).Decode(&e) != nil {
			unexpected.Add(1)
			w.WriteHeader(400)
			return
		}
		i, err := strconv.Atoi(e.ID)
		if err != nil || i < 0 || i > n || received[i].Add(1) != 1 {
			unexpected.Add(1)
		}
	}))
	defer srv.Close()
	control = srv.URL + "/"
	for i := range n {
		id := strconv.Itoa(i)
		if err := os.WriteFile(filepath.Join(dir, id+".ready"), fmt.Appendf(nil, `{"id":"%s","project":1}`, id), 0600); err != nil {
			t.Fatal(err)
		}
	}
	start := time.Now()
	if err := recoverEvents(); err != nil || backlog.Load() != int64(n) {
		t.Fatal(err, backlog.Load())
	}
	ready := time.Since(start)
	q := newDeliveryQueue()
	liveReceipts.Store(q)
	defer liveReceipts.Store(nil)
	for i := 0; i < hintCapacity; i++ {
		q.fresh <- filepath.Join(dir, strconv.Itoa(i)+".ready")
	}
	before := deferredHints.Load()
	trackStarted(1)
	if err := finish(Event{ID: strconv.Itoa(n), Project: 1}); err != nil || deferredHints.Load() != before+1 {
		t.Fatal("满队列未安全降级", err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Minute)
	done := make(chan struct{})
	go func() { defer close(done); q.run(ctx) }()
	for backlog.Load() > 0 && ctx.Err() == nil {
		time.Sleep(10 * time.Millisecond)
	}
	cancel()
	<-done
	if backlog.Load() != 0 || unexpected.Load() != 0 || inProgress.Load() != 0 {
		t.Fatal(backlog.Load(), unexpected.Load(), inProgress.Load())
	}
	for i := range received {
		if received[i].Load() != 1 {
			t.Fatal("遗漏或重复", i)
		}
	}
	files, err := os.ReadDir(dir)
	if err != nil || len(files) != 0 {
		t.Fatal(err, len(files))
	}
	t.Logf("files=%d startup=%s elapsed=%s retained=%d", n+1, ready, time.Since(start), len(q.active))
}

// 异步队列不能依赖扫描周期，重试时也必须只补交回执。
func TestWakeAndRetry(t *testing.T) {
	resetDelivery(t)
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/usage" {
			t.Errorf("意外路径 %s", r.URL.Path)
		}
		if calls.Add(1) == 1 {
			w.WriteHeader(503)
		}
	}))
	defer srv.Close()
	control = srv.URL + "/"
	q := newDeliveryQueue()
	liveReceipts.Store(q)
	defer liveReceipts.Store(nil)
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	done := make(chan struct{})
	go func() { defer close(done); q.pump(ctx, q.fresh, nil) }()
	defer func() { cancel(); <-done }()
	start := time.Now()
	trackStarted(1)
	if err := finish(Event{ID: "fast", Project: 1}); err != nil {
		t.Fatal(err)
	}
	for backlog.Load() != 0 && ctx.Err() == nil {
		time.Sleep(10 * time.Millisecond)
	}
	if calls.Load() != 2 || backlog.Load() != 0 || time.Since(start) < 750*time.Millisecond {
		t.Fatal(calls.Load(), backlog.Load(), time.Since(start))
	}
}
