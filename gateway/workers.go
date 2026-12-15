package main

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/json"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"sync"
	"sync/atomic"
	"time"
)

const leaseTTL = 6

var reclaimed atomic.Int64
var seen = struct {
	sync.Mutex
	at map[string]time.Time
}{at: map[string]time.Time{}}

// 两个入口可能分别只见到一台工作节点，汇总时按节点去重，旧心跳不可覆盖新时间。
func syncWorkers(ctx context.Context) {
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
	_, err := platform.Exec(ctx, `insert into worker_heartbeat select * from unnest($1::text[],$2::timestamptz[]) order by 1
 on conflict(node) do update set seen=greatest(worker_heartbeat.seen,excluded.seen)`, names, times)
	if err != nil {
		storeErrors.Add(1)
	}
}
func onlineWorkers() int64 {
	if platform != nil {
		ctx, cancel := context.WithTimeout(context.Background(), 300*time.Millisecond)
		defer cancel()
		var n int64
		if platform.QueryRow(ctx, "select count(*) from worker_heartbeat where seen>now()-interval '6 seconds'").Scan(&n) != nil {
			return 0
		}
		return n
	}

	seen.Lock()
	defer seen.Unlock()
	for k, at := range seen.at {
		if time.Since(at) > leaseTTL*time.Second {
			delete(seen.at, k)
		}
	}
	return int64(len(seen.at))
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
		if q.maintain() != nil {
			log.Print("批次租约回收失败")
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
	if op == "load" {
		json.NewEncoder(w).Encode(batchQueued.Load())
		return
	}
	if op == "claim" || op == "renew" {
		seen.Lock()
		if len(seen.at) < 128 {
			seen.at[a.Node] = time.Now()
		}
		seen.Unlock()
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
func runWorker(node string) {
	base := os.Getenv("NEXUS_COORDINATOR")
	if base == "" {
		base = "http://127.0.0.1:19102"
	}
	u, err := url.Parse(base)
	if err != nil || u.Host == "" || u.User != nil || u.RawQuery != "" || u.Path != "" || !(u.Scheme == "https" || u.Scheme == "http" && u.Hostname() == "127.0.0.1") || !workerName.MatchString(node) || os.Getenv("NEXUS_WORKER_TOKEN") == "" {
		log.Fatal("节点参数错误")
	}
	// 负载下降后附加槽不再领取新租约，进行中的任务仍正常提交。
	if len(node) <= 37 {
		for _, suffix := range []string{"-s1", "-s2"} {
			threshold := int64(4)
			if suffix == "-s2" {
				threshold = 12
			}
			go workerLoop(base, node+suffix, threshold)
		}
	}
	workerLoop(base, node, 0)
}
func workerLoop(base, node string, threshold int64) {
	for range time.Tick(250 * time.Millisecond) {
		if threshold > 0 {
			ctx, cancel := context.WithTimeout(context.Background(), time.Second)
			var queued int64
			status := rpc(ctx, base, "load", assignment{Node: node}, &queued)
			cancel()
			if status != 200 || queued < threshold {
				time.Sleep(750 * time.Millisecond)
				continue
			}
		}
		a := assignment{Node: node}
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		code := rpc(ctx, base, "claim", a, &a)
		cancel()
		if code != 200 {
			continue
		}
		workOne(base, a)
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
