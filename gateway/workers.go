package main

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"regexp"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

const leaseTTL = 6

var batchPressure atomic.Int64

// 老化只加速非空队列。持续拥塞仍受每进程三槽、项目配额及网关并发上限约束。
func queuePressure(n, units, age int64) int64 {
	if n == 0 {
		return 0
	}
	return max(n, units) + min(12, age/5)
}

var reclaimed atomic.Int64
var seen = struct {
	sync.Mutex
	at map[string]time.Time
}{at: map[string]time.Time{}}

// 两个入口可能分别只见到一台工作节点，汇总时按节点去重，旧心跳不可覆盖新时间。
func syncWorkers(ctx context.Context, db *pgxpool.Pool) {
	seen.Lock()
	names := []string{}
	times := []time.Time{}
	for k, t := range seen.at {
		if time.Since(t) > leaseTTL*time.Second {
			delete(seen.at, k)
			continue
		}
		names = append(names, k)
		times = append(times, t)
	}
	seen.Unlock()
	_, err := db.Exec(ctx, `insert into worker_heartbeat select * from unnest($1::text[],$2::timestamptz[]) order by 1
 on conflict(node) do update set seen=greatest(worker_heartbeat.seen,excluded.seen)`, names, times)
	if err != nil {
		storeErrors.Add(1)
	}
}

// 集群查询异常时仍按原时间戳计数，绝不因为一次采集延长心跳寿命。
var heartbeatReadFailures atomic.Int64
var remoteHeartbeats = struct {
	sync.Mutex
	at map[string]time.Time
}{}

func readHeartbeats(ctx context.Context, db *pgxpool.Pool) (map[string]time.Time, error) {

	rows, err := db.Query(ctx, "select node,seen from worker_heartbeat where seen>now()-interval '6 seconds'")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	result := make(map[string]time.Time)
	for rows.Next() {
		var name string
		var at time.Time
		if err := rows.Scan(&name, &at); err != nil {
			return nil, err
		}
		result[name] = at
	}
	return result, rows.Err()
}

func activeCount(now time.Time, local, remote map[string]time.Time) int64 {
	active := make(map[string]bool)
	for _, group := range []map[string]time.Time{local, remote} {
		for name, at := range group {
			if !at.After(now) && now.Sub(at) < leaseTTL*time.Second {
				active[slotSuffix.ReplaceAllString(name, "")] = true
			}
		}
	}
	return int64(len(active))
}

// 由单一后台循环刷新，监控抓取不会抢占批次连接或触发额外读库。
func refreshHeartbeats(ctx context.Context, db *pgxpool.Pool) {
	syncWorkers(ctx, db)
	fresh, err := readHeartbeats(ctx, db)
	if err != nil {
		heartbeatReadFailures.Add(1)
		log.Printf("心跳读取失败 class=%s", failureClass(err))
		return
	}
	remoteHeartbeats.Lock()
	remoteHeartbeats.at = fresh
	remoteHeartbeats.Unlock()
}
func onlineWorkers() int64 {
	remoteHeartbeats.Lock()
	remote := remoteHeartbeats.at
	remoteHeartbeats.Unlock()
	seen.Lock()
	defer seen.Unlock()
	now := time.Now()
	for name, at := range seen.at {
		if now.Sub(at) >= leaseTTL*time.Second {
			delete(seen.at, name)
		}
	}
	return activeCount(now, seen.at, remote)
}

var maintenanceFailures, maintenanceMS atomic.Int64

// 派生执行槽与进程共享故障域，只按物理工作进程计数。
var slotSuffix = regexp.MustCompile("-s[12]$")

func markWorker(name string) {
	name = slotSuffix.ReplaceAllString(name, "")
	seen.Lock()
	defer seen.Unlock()
	if _, known := seen.at[name]; known || len(seen.at) < 128 {
		seen.at[name] = time.Now()
	}
}

// 只输出错误类型和 SQLSTATE，禁止将连接串、请求正文写入日志。
func failureClass(err error) string {
	var pg *pgconn.PgError
	if errors.As(err, &pg) {
		return pg.Code
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "deadline"
	}
	if errors.Is(err, context.Canceled) {
		return "cancelled"
	}
	return fmt.Sprintf("%T", err)
}

var workerName = regexp.MustCompile("^[a-zA-Z0-9_-]{1,40}$")

type assignment struct {
	Node, Batch, ID string
	Index           int
	Result          *itemResult
}
type envelope struct {
	Status  int
	Headers http.Header
	Body    []byte
}

// 未出站的租约可回收。已进入推理阶段的租约一旦失联只能转未知，不重发。
func (q *jobs) expire(now int64) error {
	for id, b := range q.all {
		for i, t := range b.Items {
			if (t.State != leased && t.State != running) || t.Until > now {
				continue
			}
			j := b.copy()
			if t.State == leased {
				j.Items[i] = itemResult{State: queued, Attempts: t.Attempts}
				reclaimed.Add(1)
			} else {
				t.State = uncertain
				t.Error = "worker_lost"
				t.Until = 0
				j.Items[i] = t
				jobUnknown.Add(1)
			}
			if err := q.save(id, j); err != nil {
				return err
			}
		}
	}
	return nil
}
func (q *jobs) expireLoop() {
	for range time.Tick(time.Second) {
		start := time.Now()
		err := q.maintain()
		maintenanceMS.Store(time.Since(start).Milliseconds())
		if err != nil {
			maintenanceFailures.Add(1)
			log.Printf("批次维护失败 class=%s elapsed_ms=%d", failureClass(err), maintenanceMS.Load())
		}
	}
}

// 每次续租、出站和提交都核对节点、尝试编号、状态与到期时间，旧节点不能覆盖新结果。
func (q *jobs) transition(op string, a assignment) (int, any) {
	if q.pool != nil {
		var status int
		var data any
		key := a.Batch
		if op == "claim" {
			key = a.Node
		}
		scope := "item"
		if op == "claim" {
			scope = "claim"
		}
		if err := q.scoped(scope, key, Key{}, func(v *jobs) error { status, data = v.transition(op, a); return nil }); err != nil {
			return 503, nil
		}
		return status, data
	}
	q.Lock()
	defer q.Unlock()
	now := time.Now().Unix()
	if op == "claim" {
		s := current.Load()
		if s == nil || s.Until <= now {
			return 503, nil
		}
		if q.expire(now) != nil || q.prune(now) != nil {
			return 503, nil
		}
		for _, b := range q.all {
			for _, t := range b.Items {
				if t.Worker == a.Node && (t.State == running || t.State == leased) {
					return 204, nil
				}
			}
		}
		id, i := q.pick(now)
		if id == "" {
			return 204, nil
		}
		j := q.all[id].copy()
		rid := newRequestID()
		j.Items[i] = itemResult{State: leased, ID: rid, Attempts: j.Items[i].Attempts, Worker: a.Node, Until: now + leaseTTL}
		if q.save(id, j) != nil {
			return 503, nil
		}
		q.lastProject = j.Owner.Project
		return 200, assignment{Node: a.Node, Batch: id, ID: rid, Index: i}
	}
	b, ok := q.all[a.Batch]
	if !ok || a.Index < 0 || a.Index >= len(b.Items) {
		return 409, nil
	}
	j := b.copy()
	t := j.Items[a.Index]
	if t.ID != a.ID || t.Worker != a.Node || t.Until <= now {
		return 409, nil
	}
	switch op {
	case "renew":
		if t.State != running && t.State != leased {
			return 409, nil
		}
		t.Until = now + leaseTTL
	case "dispatch":
		if t.State != leased {
			return 409, nil
		}
		t.State = running
		t.Attempts++
		t.Until = now + leaseTTL
	case "commit":
		if t.State != running || a.Result == nil {
			return 409, nil
		}
		x := *a.Result
		if x.ID != t.ID || x.Worker != t.Worker || x.Attempts != t.Attempts || len(x.Text) > 32768 {
			return 409, nil
		}
		switch x.State {
		case queued:
			if x.Attempts >= 3 || !retryable(x.Error) || t.Error != x.Error {
				return 409, nil
			}
			x.Next = now + int64(1<<x.Attempts)
			jobRetries.Add(1)
		case uncertain:
			jobUnknown.Add(1)
		case succeeded, jobFailed:
			// 只接受协调器已记录的出站前失败作为人工重投凭据。
			x.Replay = x.State == jobFailed && retryable(t.Error) && t.Error == x.Error
		default:
			return 409, nil
		}
		x.Until = 0
		t = x
	default:
		return 404, nil
	}
	j.Items[a.Index] = t
	if q.save(a.Batch, j) != nil {
		return 503, nil
	}
	if op == "dispatch" {
		return 200, j
	}
	return 200, nil
}
func retryable(code string) bool {
	switch code {
	case "policy_unavailable", "gateway_concurrency_limit", "circuit_open", "no_replica", "storage_unavailable":
		return true
	}
	return false
}
func (q *jobs) workerAPI(w http.ResponseWriter, r *http.Request) {
	token := os.Getenv("NEXUS_WORKER_TOKEN")
	if token == "" || subtle.ConstantTimeCompare([]byte(token), []byte(r.Header.Get("X-Worker"))) != 1 {
		w.WriteHeader(403)
		return
	}
	var a assignment
	if json.NewDecoder(http.MaxBytesReader(w, r.Body, 256<<10)).Decode(&a) != nil || !workerName.MatchString(a.Node) {
		w.WriteHeader(400)
		return
	}
	op := r.PathValue("op")
	if !workerOperation(op) {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	if op == "heartbeat" {
		markWorker(a.Node)
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if op == "claim-set" {
		// 多槽一次领取，仍为每个条目保留独立的密钥、租约、用量和错误结果。
		tasks := []assignment{}
		names := []string{a.Node}
		if len(a.Node) <= 37 {
			for i, limit := range []int64{4, 12} {
				if max(batchQueued.Load(), batchPressure.Load()) >= limit {
					names = append(names, a.Node+[]string{"-s1", "-s2"}[i])
				}
			}
		}
		markWorker(a.Node)
		for _, name := range names {
			if r.Context().Err() != nil || (a.Index > 0 && len(tasks) >= a.Index) {
				break
			}
			status, value := q.transition("claim", assignment{Node: name})
			if status == 200 {
				tasks = append(tasks, value.(assignment))
			}
		}
		json.NewEncoder(w).Encode(tasks)
		return
	}
	if op == "load" {
		json.NewEncoder(w).Encode(max(batchQueued.Load(), batchPressure.Load()))
		return
	}
	if op == "claim" || op == "renew" {
		markWorker(a.Node)
	}
	status, data := q.transition(op, a)
	if status != 200 {
		w.WriteHeader(status)
		return
	}
	// 模型出口留在网关，工作节点无需供应商凭据或项目密钥。
	if op == "dispatch" {
		j := data.(batch)
		res := invoke(j, a.Index)
		// 重试资格来自网关的出站结果，不能由工作节点的提交单方决定。
		if res.Code != 200 {
			var failure struct{ Error struct{ Code string } }
			if json.Unmarshal(res.Body.Bytes(), &failure) == nil && retryable(failure.Error.Code) {
				if q.allowRetry(a, failure.Error.Code) != nil {
					log.Print("任务重试资格保存失败")
				}
			}
		}
		data = struct {
			Item     itemResult
			Response envelope
		}{j.Items[a.Index], envelope{res.Code, res.headers, res.Body.Bytes()}}
	}
	writeJSON(w, 200, data)
}

var workerClient = &http.Client{CheckRedirect: noRedirect}

func rpc(ctx context.Context, base, op string, a assignment, out any) int {
	body, _ := json.Marshal(a)
	req, e := http.NewRequestWithContext(ctx, "POST", base+"/internal/batch/"+op, bytes.NewReader(body))
	if e != nil {
		return 0
	}
	req.Header.Set("X-Worker", os.Getenv("NEXUS_WORKER_TOKEN"))
	resp, e := workerClient.Do(req)
	if e != nil {
		return 0
	}
	defer resp.Body.Close()
	if resp.StatusCode == 200 && out != nil {
		if json.NewDecoder(io.LimitReader(resp.Body, 4<<20)).Decode(out) != nil {
			return 0
		}
	} else {
		io.Copy(io.Discard, resp.Body)
	}
	return resp.StatusCode
}

// 存活探测独立于领取、租约和数据库。双机入口在本机固定拓扑下分别上报，不让轮询长期偏向一侧。
func beatLoop(stop context.Context, base, node string) {
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for {
		ctx, cancel := context.WithTimeout(stop, 750*time.Millisecond)
		status := rpc(ctx, base, "heartbeat", assignment{Node: node}, nil)
		if path := os.Getenv("NEXUS_PULSE"); path != "" && status == http.StatusNoContent {
			if err := os.WriteFile(path, []byte(node), 0600); err != nil {
				log.Printf("节点探针写入失败: %v", err)
			}
		}
		cancel()
		select {
		case <-stop.Done():
			return
		case <-ticker.C:
		}
	}
}

func runWorker(node string) {
	base := os.Getenv("NEXUS_COORDINATOR")
	if base == "" {
		base = "http://127.0.0.1:19102"
	}
	u, err := url.Parse(base)
	if err != nil || u.Host == "" || u.User != nil || u.RawQuery != "" || u.Path != "" || !(u.Scheme == "https" || u.Scheme == "http" && u.Hostname() == "127.0.0.1") || !workerName.MatchString(node) || os.Getenv("NEXUS_WORKER_TOKEN") == "" {
		log.Fatal("节点参数错误")
	}
	// 租约所在节点槽仍在执行时不会重复领取。组内并行出站，不将不同租户的提示词拼接。
	slots := make(chan struct{}, 3)
	stop, release := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer release()
	if base == "http://127.0.0.1:19120" {
		for _, port := range []string{"19102", "19109"} {
			go beatLoop(stop, "http://127.0.0.1:"+port, node)
		}
	} else {
		go beatLoop(stop, base, node)
	}
	ticker := time.NewTicker(250 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-stop.Done():
			// 停止领取并等待已有调用完成，避免缩容触发未知出站状态。
			for range cap(slots) {
				slots <- struct{}{}
			}
			return
		case <-ticker.C:
		}
		if len(slots) == cap(slots) {
			continue
		}
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		var tasks []assignment
		status := rpc(ctx, base, "claim-set", assignment{Node: node, Index: cap(slots) - len(slots)}, &tasks)
		cancel()
		// 空队列和存储故障时减少领取事务；独立心跳照常发送。
		if status != 200 || len(tasks) == 0 {
			ticker.Reset(time.Second)
			continue
		}
		ticker.Reset(250 * time.Millisecond)
		for _, task := range tasks {
			select {
			case slots <- struct{}{}:
				go func(t assignment) { defer func() { <-slots }(); workOne(base, t) }(task)
			default: // 槽位变化时未出站的领取可由租约回收。
			}
		}
	}
}
func workOne(base string, a assignment) {
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Second)
	defer cancel()
	go func(copy assignment) {
		ticker := time.NewTicker(2 * time.Second)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				beat, stop := context.WithTimeout(ctx, time.Second)
				status := rpc(beat, base, "renew", copy, nil)
				stop()
				if status == 409 {
					return
				}
			}
		}
	}(a)
	var result struct {
		Item     itemResult
		Response envelope
	}
	if rpc(ctx, base, "dispatch", a, &result) != 200 {
		return
	}
	v := result.Response
	item := decodeJob(result.Item, &jobResponse{headers: v.Headers, Code: v.Status, Body: *bytes.NewBuffer(v.Body)})
	a.Result = &item
	// 仅允许对同一尝试的终态写入进行有限重试。
	for i := 0; i < 3; i++ {
		attempt, stop := context.WithTimeout(ctx, 2*time.Second)
		status := rpc(attempt, base, "commit", a, nil)
		stop()
		if status == 200 || status == 409 {
			return
		}
		time.Sleep(300 * time.Millisecond)
	}
}
