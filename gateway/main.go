package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"strings"
	"sync/atomic"
	"time"
)

var releaseErrors atomic.Int64
var rejected, completed, cancelled, failed, unknown, storeErrors atomic.Int64

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(v)
}
func fail(w http.ResponseWriter, status int, code string) {
	rejected.Add(1)
	writeJSON(w, status, map[string]any{"error": map[string]string{"code": code, "message": http.StatusText(status), "type": "gateway_error"}})
}

// 缺少灰度字段的旧快照仍为全量。双版本必须来自同一项目的相邻发布。
func (r Route) validRollout() bool {
	if r.Baseline == 0 {
		return (r.Percent == 0 || r.Percent == 100) && r.Stable == ""
	}
	return r.Percent > 0 && r.Percent < 100 && r.Baseline > 0 && r.Baseline == r.Revision-1 && r.Stable != "" && r.Stable != r.Model
}

// 对密钥编号稳定分桶，不信任客户端提供的分流头，也不改变快照原件。
func (r Route) forKey(key string) Route {
	if r.Baseline != 0 {
		sum := sha256.Sum256([]byte(fmt.Sprintf("%d/%s", r.Project, key)))
		if int(binary.BigEndian.Uint32(sum[:4])%100) >= r.Percent {
			r = r.stableRoute()
		}
	}
	return r
}

func resolve(s *Snapshot, h string) (Key, Route, bool) {
	if strings.HasPrefix(h, "Bearer ") {
		sum := sha256.Sum256([]byte(h[7:]))
		var digest [2 * sha256.Size]byte
		hex.Encode(digest[:], sum[:])
		i, ok := s.byDigest[string(digest[:])]
		return s.target(i, ok)
	}
	return Key{}, Route{}, false
}

// 解析上游独立用量帧，缺少计数时保留未知。
func normalize(b []byte, e *Event, start time.Time, requested ...string) ([]byte, bool, error) {
	var m map[string]json.RawMessage
	if json.Unmarshal(b, &m) != nil || m["choices"] == nil {
		return nil, false, errors.New("非法响应")
	}
	var choices []struct {
		Delta   Message
		Message Message
	}
	if json.Unmarshal(m["choices"], &choices) != nil {
		return nil, false, errors.New("非法选项")
	}
	if len(choices) > 0 && (choices[0].Delta.Content != "" || choices[0].Message.Content != "") && e.First == nil {
		t := time.Since(start).Milliseconds()
		e.First = &t
	}
	var u struct {
		Input   *int            `json:"prompt_tokens"`
		Output  *int            `json:"completion_tokens"`
		Details json.RawMessage `json:"prompt_tokens_details"`
	}
	if json.Unmarshal(m["usage"], &u) == nil && u.Input != nil && u.Output != nil && *u.Input >= 0 && *u.Output >= 0 {
		e.Input = u.Input
		e.Output = u.Output
		// 可选明细异常不能抹掉有效用量，也不能沿用上一帧缓存量。
		e.Cached = nil
		var details struct {
			Cached *int `json:"cached_tokens"`
		}
		if json.Unmarshal(u.Details, &details) == nil && details.Cached != nil && *details.Cached >= 0 && *details.Cached <= *u.Input {
			e.Cached = details.Cached
		}
	}
	name := alias
	if len(requested) > 0 && requested[0] != "" {
		name = requested[0]
	}
	m["model"], _ = json.Marshal(name)
	out, err := json.Marshal(m)
	return out, len(choices) == 0, err
}

// SSE 按空行分帧，直到真正收到结束标志才写成功。
func proxy(w http.ResponseWriter, resp *http.Response, c Chat, e *Event, start time.Time, capture *[]byte) (bool, bool) {
	if !c.Stream {
		b, err := io.ReadAll(io.LimitReader(resp.Body, 2<<20))
		if err != nil {
			return false, false
		}
		out, empty, err := normalize(b, e, start, c.Model)
		if err != nil || empty {
			return false, false
		}
		w.Header().Set("Content-Type", "application/json")
		*capture = out
		_, err = w.Write(out)
		return true, err == nil
	}
	s := bufio.NewScanner(resp.Body)
	s.Buffer(make([]byte, 4096), 1<<20)
	var data []byte
	sent := false
	for s.Scan() {
		line := s.Bytes()
		if bytes.HasPrefix(line, []byte("data:")) {
			if len(data) > 0 {
				data = append(data, '\n')
			}
			data = append(data, bytes.TrimSpace(line[5:])...)
			if len(data) > 1<<20 {
				return sent, false
			}
		}
		if len(line) != 0 || len(data) == 0 {
			continue
		}
		done := string(data) == "[DONE]"
		if !done {
			out, empty, err := normalize(data, e, start, c.Model)
			if err != nil {
				return sent, false
			}
			if empty && !c.Options.Include {
				data = nil
				continue
			}
			data = out
		}
		if !sent {
			w.Header().Set("Content-Type", "text/event-stream")
			w.Header().Set("Cache-Control", "no-store")
		}
		sent = true
		if _, err := fmt.Fprintf(w, "data: %s\n\n", data); err != nil {
			return true, false
		}
		if http.NewResponseController(w).Flush() != nil {
			return true, false
		}
		if done {
			return true, true
		}
		data = nil
	}
	return sent, false
}
func newRequestID() string {
	id := make([]byte, 16)
	rand.Read(id)
	id[6] = id[6]&0x0f | 0x40
	id[8] = id[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", id[:4], id[4:6], id[6:8], id[8:10], id[10:])
}
func infer(w http.ResponseWriter, r *http.Request) {
	inferWithID(w, r, newRequestID())
}

// 仅内部批工作器可以复用领取时已持久化的请求编号。
func inferWithID(w http.ResponseWriter, r *http.Request, rid string) {
	start := time.Now()
	// 整条请求共用截止时间，给 HTTP 写回和收尾留出余量。
	caller := r.Context()
	deadline, stop := context.WithTimeout(caller, 30*time.Second)
	defer stop()
	r = r.WithContext(deadline)
	w.Header().Set("X-Request-Id", rid)
	root, parent := startRequest(r.Context(), r.Header.Get("traceparent"), rid)
	writer := &trackedWriter{w, 200}
	w = writer
	defer func() { finishRequest(root, writer.status, caller.Err()) }()
	trace := root.SpanContext().TraceID().String()
	w.Header().Set("X-Trace-Id", trace)
	call := inference{w: w, r: r, id: rid, parent: parent, traceID: trace, root: root, start: start, caller: caller}
	call.validate()
}

func metrics(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4")
	resourceMetrics(w)
	for reason, label := range exclusionNames {
		fmt.Fprintf(w, "nexus_router_coverage_total{reason=%q} %d\n", label, shadowCoverage[reason].Load())
	}
	if platform != nil {
		stats := platform.Stat()
		fmt.Fprintf(w, "nexus_pool_acquired %d\nnexus_pool_max %d\nnexus_pool_wait_total %d\nnexus_pool_cancel_total %d\n", stats.AcquiredConns(), stats.MaxConns(), stats.EmptyAcquireCount(), stats.CanceledAcquireCount())
		fmt.Fprintf(w, "nexus_pool_wait_seconds_total %f\n", stats.EmptyAcquireWaitTime().Seconds())
	}
	v, rollback := int64(0), int64(0)
	if s := current.Load(); s != nil && s.Until > time.Now().Unix() {
		v = s.Version
		for _, route := range s.Routes {
			if route.Automatic {
				rollback++
			}
		}
	}
	for name, value := range map[string]int64{
		"context_trimmed_bytes_total":    trimmedBytes.Load(),
		"router_shadow_eligible_total":   shadowEligible.Load(),
		"router_shadow_economy_total":    shadowEconomy.Load(),
		"decision_pending":               decisionPending.Load(),
		"decision_gaps":                  decisionGaps.Load(),
		"decision_conflicts":             decisionConflicts.Load(),
		"decision_errors_total":          lostDecisions.Load(),
		"redis_errors_total":             cacheFaults.Load(),
		"merged_total":                   merged.Load(),
		"preheated_total":                preheated.Load(),
		"local_failover_total":           failovers.Load(),
		"header_pressure_total":          headerPressure.Load(),
		"rollback_active":                rollback,
		"budget_owner":                   map[bool]int64{true: 1}[budgetOwner()],
		"workers_online":                 onlineWorkers(),
		"batch_maintenance_errors_total": maintenanceFailures.Load(),
		"batch_maintenance_ms":           maintenanceMS.Load(),
		"snapshot_auth_reused_total":     authReused.Load(),
		"snapshot_routes_reused_total":   routesReused.Load(),
		"snapshot_errors_total":          snapshotErrors.Load(),
		"strategy_errors_total":          strategyErrors.Load(),
		"risk_audit_lost_total":          lostRisks.Load(),
		"heartbeat_read_errors_total":    heartbeatReadFailures.Load(),
		"vector_hits_total":              vectorHits.Load(),
		"vector_errors_total":            vectorErrors.Load(),
		"embedding_tokens_total":         embeddingTokens.Load(),
		"lease_reclaimed_total":          reclaimed.Load(),
		"batch_retries_total":            jobRetries.Load(),
		"batch_unknown_total":            jobUnknown.Load(),
		"readiness_db_retries_total":     readinessRetries.Load(),
		"readiness_db_timeouts_total":    readinessTimeouts.Load(),
		"readiness_db_errors_total":      readinessFailures.Load(),
		"cache_hits_total":               hits.Load(),
		"cache_misses_total":             misses.Load(),
		"cache_evictions_total":          evicted.Load(),
		"cache_saved_tokens_total":       savedTokens.Load(),
		"cache_saved_nanousd_total":      savedNano.Load(),
		"cache_unpriced_hits_total":      unpriced.Load(),
		"smart_routes_total":             smartCalls.Load(),
		"no_replica_total":               noReplica.Load(),
		"circuit_open_total":             opens.Load(),
		"circuit_blocked_total":          blocked.Load(),
		"quota_denied_total":             quotaDenied.Load(),
		"active":                         int64(gate.count()),
		"tenant_queue_rejected_total":    projectQueueRejected.Load(),
		"admission_limit":                int64(gate.capacity()),
		"model_pressure_total":           modelPressure.Load(),
		"completed_total":                completed.Load(),
		"rejected_total":                 rejected.Load(),
		"cancelled_total":                cancelled.Load(),
		"failed_total":                   failed.Load(),
		"unknown_total":                  unknown.Load(),
		"policy_notifications_total":     wakes.Load(),
		"policy_listener_errors_total":   listenFailures.Load(),
		"release_errors_total":           releaseErrors.Load(),
		"usage_started":                  inProgress.Load(),
		"usage_isolated":                 isolated.Load(),
		"usage_oldest_seconds":           receiptAge(),
		"usage_deferred_total":           deferredHints.Load(),
		"usage_reconciliation_total":     scans.Load(),
		"usage_retries":                  retryDepth.Load(),
		"batch_queue_age_seconds":        batchQueueAge.Load(),
		"batch_queued":                   batchQueued.Load(),
		"pending":                        backlog.Load(),
		"policy":                         v,
		"storage_errors_total":           storeErrors.Load(),
		"conflicts_total":                conflicts.Load(),
	} {
		fmt.Fprintf(w, "nexus_%s %d\n", name, value)
	}
}
func main() {
	if len(os.Args) == 2 && os.Args[1] == "probe-worker" {
		if !pulseFresh(os.Getenv("NEXUS_PULSE"), time.Now()) {
			os.Exit(1)
		}
		return
	}
	if len(os.Args) == 2 && os.Args[1] == "ingress" {
		runIngress()
		return
	}
	if len(os.Args) == 2 && os.Args[1] == "transfer" {
		if err := transfer(); err != nil {
			log.Fatal(err)
		}
		return
	}
	if len(os.Args) == 2 && os.Args[1] == "calibrate" {
		if e := calibrate(); e != nil {
			log.Fatal(e)
		}
		return
	}
	if len(os.Args) == 3 && os.Args[1] == "worker" {
		runWorker(os.Args[2])
		return
	}
	if err := initTracing(); err != nil {
		log.Fatal(err)
	}
	if os.Getenv("NEXUS_PROVIDER") != "" {
		upstream.Transport.(*http.Transport).ResponseHeaderTimeout = 20 * time.Second
	}
	if os.Getenv("CONTROL_SERVICE_TOKEN") == "" {
		log.Fatal("缺少服务令牌")
	}
	addr := "127.0.0.1:19102"
	if rollingSpare() {
		if os.Getenv("NEXUS_WORKSPACE") != "docker" || os.Getenv("NEXUS_BATCH_STORE") != "postgres" || budgetOwner() || !openAIWorkspace() {
			log.Fatal("临时副本仅用于共享调度的备用工作区")
		}
		addr = "127.0.0.1:19138"
		dir = ".local/secondary"
	} else if os.Getenv("NEXUS_SECONDARY") == "1" {
		addr = "127.0.0.1:19109"
		dir = ".local/secondary"
	}
	if err := os.MkdirAll(dir, 0700); err != nil {
		log.Fatal(err)
	}
	if err := recoverEvents(); err != nil {
		log.Fatal(err)
	}
	receipts := newDeliveryQueue()
	liveReceipts.Store(receipts)
	go receipts.run(context.Background())
	if !openAIWorkspace() {
		for i := range urls {
			go probe(i)
		}
	}
	mux := http.NewServeMux()
	if os.Getenv("NEXUS_SECONDARY") != "1" || os.Getenv("NEXUS_BATCH_STORE") == "postgres" {
		initVectors()
		if err := registerJobs(mux); err != nil {
			log.Fatal(err)
		}
	}
	if durableDecisions() {
		if platform == nil {
			log.Fatal("持久决策需要平台数据库")
		}
		if err := recoverDecisions(); err != nil {
			log.Fatal(err)
		}
		go retryDecisions(context.Background(), platform)
	}
	go syncSnapshots(context.Background())
	mux.HandleFunc("GET /ready", ready)
	mux.HandleFunc("GET /internal/nodes", nodes)
	mux.HandleFunc("GET /internal/vectors", vectorStatus)
	if !openAIWorkspace() {
		mux.HandleFunc("POST /internal/experiment", experiment)
	}
	mux.HandleFunc("GET /metrics", metrics)
	mux.HandleFunc("GET /v1/models", infer)
	mux.HandleFunc("GET /v1/capabilities", infer)
	mux.HandleFunc("GET /v1/requests/{id}", requestReceipt)
	mux.HandleFunc("POST /v1/memory", memory)
	mux.HandleFunc("DELETE /v1/memory", memory)
	mux.HandleFunc("POST /v1/chat/completions", infer)
	taskRoutes(mux)
	server := http.Server{Addr: addr, Handler: classifiedRoutes(mux), ReadTimeout: 5 * time.Second, WriteTimeout: 35 * time.Second, IdleTimeout: 30 * time.Second}
	if err := serveGateway(&server); err != nil {
		log.Fatal(err)
	}
}
