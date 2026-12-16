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
func normalize(b []byte, e *Event, start time.Time) ([]byte, bool, error) {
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
	m["model"], _ = json.Marshal(alias)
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
		out, empty, err := normalize(b, e, start)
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
			out, empty, err := normalize(data, e, start)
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
	s := current.Load()
	if s == nil || s.Until <= start.Unix() {
		fail(w, 503, "policy_unavailable")
		return
	}
	k, route, ok := authorize(r, s)
	if !ok {
		fail(w, 401, "invalid_key")
		return
	}
	if hint := r.Header.Get("X-Expected-Project"); hint != "" && hint != fmt.Sprint(k.Project) {
		fail(w, 403, "scope_denied")
		return
	}
	if r.URL.Path == "/v1/models" {
		if !route.permitsModel() || (openAIWorkspace() && route.Provider != "openai") {
			writeJSON(w, 200, map[string]any{"object": "list", "data": []any{}})
			return
		}
		writeJSON(w, 200, map[string]any{"object": "list", "data": []any{map[string]string{"id": alias, "object": "model"}}})
		return
	}
	var c Chat
	raw, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 64<<10))
	if err != nil {
		fail(w, 413, "payload_too_large")
		return
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if dec.Decode(&c) != nil || dec.Decode(new(any)) != io.EOF || len(c.Messages) == 0 || c.Max < 0 || c.Max > 2048 {
		fail(w, 400, "invalid_request")
		return
	}
	for _, m := range c.Messages {
		if (m.Role != "user" && m.Role != "assistant" && m.Role != "system") || m.Content == "" {
			fail(w, 400, "invalid_request")
			return
		}
	}
	if c.Model != alias {
		fail(w, 404, "model_not_found")
		return
	}
	if c.Max == 0 {
		var fields map[string]json.RawMessage
		if json.Unmarshal(raw, &fields) != nil || fields["max_tokens"] != nil {
			fail(w, 400, "invalid_request")
			return
		}
		c.Max = 128
	}
	// 读取慢请求体后重新取授权，避免跨越吊销窗口。
	s = current.Load()
	if s.Until <= time.Now().Unix() {
		fail(w, 503, "policy_unavailable")
		return
	}
	k, route, ok = authorize(r, s)
	if !ok {
		fail(w, 401, "invalid_key")
		return
	}
	// 提前拒绝备用副本，避免产生计费预留或自动摘要。
	if openAIWorkspace() && !budgetOwner() {
		fail(w, 503, "budget_owner_inactive")
		return
	}
	// 以原始请求语义区分幂等冲突，不存储原文或访问凭据。
	requestHash := ""
	if r.Header.Get("Idempotency-Key") != "" {
		requestHash = hashText(packed([]any{"chat", k.ID, c, r.Header.Get("X-Nexus-Context"), r.Header.Get("X-Nexus-Session"), r.Header.Get("X-Nexus-Route"), r.Header.Get("X-Nexus-Prompt"), r.Header.Get("X-Nexus-Budget"), r.Header.Get("X-Nexus-Recall")}))
	}
	if !screenInput(w, route, rid, c.Messages) {
		return
	}
	if route.Inspect && c.Stream {
		fail(w, 400, "output_check_requires_json")
		return
	}
	preparing := r.Header.Get("X-Nexus-Context") == "auto"
	if preparing {
		if route.NoStream && c.Stream {
			fail(w, 400, "model_stream_disabled")
			return
		}
		if !route.permitsModel() {
			risk(k.Project, rid, "MODEL", "BLOCK")
			fail(w, 403, "model_denied")
			return
		}
		if !claimTicket(w, r.Header, route, k, rid, requestHash) {
			return
		}
	}
	switch r.Header.Get("X-Nexus-Context") {
	case "", "off":
	case "auto":
		if !adaptiveContext(r, w, k, &c) {
			fail(w, 422, "context_not_prepared")
			return
		}
		// 真实摘要期间可能已发生权限变更。
		if current.Load().Version != s.Version || s.Until <= time.Now().Unix() || !k.Expires.After(time.Now()) {
			fail(w, 409, "policy_changed")
			return
		}
	case "window":
		if !window(&c, w) {
			fail(w, 400, "invalid_context")
			return
		}
	default:
		fail(w, 400, "invalid_context")
		return
	}
	if openAIWorkspace() && route.Provider == "openai" && (len(c.Messages) > 32 || !withinInputLimit(c)) {
		fail(w, 400, "invalid_request")
		return
	}
	if openAIWorkspace() && route.Provider != "openai" {
		fail(w, 403, "provider_disabled")
		return
	}
	bindNode(w, s)
	auto := r.Header.Get("X-Nexus-Route") == "auto"
	policy := s.strategies[k.Project]
	// 自动摘要在前置占位之后可能改变分类。有限流的请求固定在已计数的原模型上。
	route, d := plan(policy, route, c, auto && !(preparing && route.ModelRPM > 0))
	if auto {
		if alternate, ok := failoverLocal(route); ok {
			route = alternate
			d.Reason = "local_failover"
			failovers.Add(1)
			w.Header().Set("X-Nexus-Provider", route.Provider)
		}
		smartCalls.Add(1)
		w.Header().Set("X-Route-Reason", d.Reason)
	}
	if platform != nil {
		if client := r.Header.Get("X-Nexus-User"); client != "" && len(client) <= 128 {
			w.Header().Set("X-Client-Tag", hashText(k.ID + "/user/" + client)[:20])
		}
		defer recordDecision(w, rid, trace, k, route, &d, start)
	}
	if r.Header.Get("X-Nexus-Prompt") == "active" {
		if !applyPrompt(&c, policy, k, &d) {
			fail(w, 400, "prompt_unavailable")
			return
		}
		w.Header().Set("X-Prompt-Version", fmt.Sprint(d.Prompt))
	}
	if !route.permitsModel() {
		risk(k.Project, rid, "MODEL", "BLOCK")
		fail(w, 403, "model_denied")
		return
	}
	if (preparing || d.Prompt != 0) && !screenInput(w, route, rid, c.Messages) {
		return
	}
	// 按最终模型校验，模板和召回内容同样占用上下文。
	if route.NoStream && c.Stream {
		fail(w, 400, "model_stream_disabled")
		return
	}
	if route.ContextLimit > 0 && amount(c.Messages)+c.Max > route.ContextLimit {
		fail(w, 400, "model_context_limit")
		return
	}
	if !preparing && !claimTicket(w, r.Header, route, k, rid, requestHash) {
		return
	}
	w.Header().Set("X-Nexus-Model", route.Model)
	w.Header().Set("X-Route-Revision", fmt.Sprint(route.Revision))
	queued := time.Now()
	rules := s.rules(k.Project)
	queueDone := startStage(parent, "gateway.queue")
	admitted := gate.admit(r.Context(), rules, c)
	queueDone(admitted)
	if !admitted {
		w.Header().Set("Retry-After", "1")
		fail(w, 429, "gateway_concurrency_limit")
		return
	}
	defer gate.leave(rules)
	queueMS := time.Since(queued).Milliseconds()
	if s.Until <= time.Now().Unix() || !k.Expires.After(time.Now()) || current.Load().Version != s.Version {
		fail(w, 503, "policy_unavailable")
		return
	}
	mode := r.Header.Get("X-Nexus-Cache")
	cacheable := !route.Inspect && (mode == "semantic" || mode == "vector") && !c.Stream && len(c.Messages) == 1 && c.Messages[0].Role == "user" && (route.Provider == "mock" || route.Provider == "openai")
	var ck cacheKey
	var probe probeVector
	held, denied := false, false
	defer func() {
		if held {
			b, _ := json.Marshal(map[string]any{"id": rid, "project": k.Project})
			if internal("release-unused", b, nil, parent) != 200 {
				releaseErrors.Add(1)
			}
		}
	}()
	admitEmbedding := func() bool {
		if backlog.Load() > 10000 || deadline.Err() != nil {
			fail(w, 503, "storage_unavailable")
			denied = true
			return false
		}
		status := reserve(rules, c, route, rid, parent, k.ID)
		if status != 200 {
			if status == 429 {
				quotaDenied.Add(1)
				fail(w, 429, "quota_exhausted")
			} else {
				fail(w, 503, "quota_unavailable")
			}
			denied = true
			return false
		}
		held = true
		return true
	}
	if cacheable && !volatileQuestion.MatchString(c.Messages[0].Content) && !contamination.MatchString(c.Messages[0].Content) {
		ck = keyVersion(policy, d, scopedFingerprint(k, route, c, policy.Feedback))
		if task, topic, _ := taskScope(c.Messages[0].Content); topic != "" {
			w.Header().Set("X-Vector-Task", task)
			w.Header().Set("X-Topic-Group", hashText(k.ID + "/" + task + "/" + topic)[:20])
			w.Header().Set("X-Phrase-Group", hashText(k.ID + "/" + c.Messages[0].Content)[:20])
		}
		if a, ok := lookup(ck); ok && safeHit(a, w) {
			hotHit(ck)
			w.Header().Set("X-Cache-Source", "memory")
			serveHit(w, a, rules, rid, parent)
			return
		}
		cacheDone := startStage(parent, "gateway.cache")
		shared, source, unlock := coalesce(deadline, ck, rid)
		cacheDone(source != "busy")
		defer unlock()
		if source == "busy" {
			fail(w, 503, "cache_fill_unavailable")
			return
		}
		if current.Load().Version != s.Version || s.Until <= time.Now().Unix() || !k.Expires.After(time.Now()) {
			fail(w, 503, "policy_unavailable")
			return
		}
		if source != "" && safeHit(shared, w) {
			hotHit(ck)
			warmLocal(ck, shared)
			w.Header().Set("X-Cache-Source", source)
			serveHit(w, shared, rules, rid, parent)
			return
		}
		if mode == "vector" && vectors != nil {
			var a answer
			var ok bool
			probe, a, ok = vectors.search(r.Context(), k, route, c, rid, w, policy, admitEmbedding)
			if denied {
				return
			}
			if s.Until <= time.Now().Unix() || !k.Expires.After(time.Now()) || current.Load().Version != s.Version {
				fail(w, 503, "policy_unavailable")
				return
			}
			if ok {
				warmLocal(ck, a)
				rememberShared(deadline, ck, a)
				w.Header().Set("X-Cache-Source", "pgvector")
				if held {
					rules.Strict = false
				}
				serveHit(w, a, rules, rid, parent)
				return
			}
		}
		if mode == "vector" && probe.scope == "" {
			w.Header().Set("X-Cache-Source", "fallback")
		}
		misses.Add(1)
		w.Header().Set("X-Nexus-Cache", "miss")
	}
	if route.Provider == "mock" && len(s.Rules) > 0 {
		c.Model = route.Model
	}
	ctx := r.Context()
	outcome := neutral
	if route.Provider != "mock" {
		release, busy := permit(route.Provider + "/" + route.Model)
		if busy {
			w.Header().Set("Retry-After", "1")
			fail(w, 429, "gateway_concurrency_limit")
			return
		}
		if release == nil {
			blocked.Add(1)
			w.Header().Set("Retry-After", "15")
			fail(w, 503, "circuit_open")
			return
		}
		defer func() { release(outcome) }()
	}
	req, err := request(ctx, route, c)
	if err != nil {
		fail(w, 503, "provider_disabled")
		return
	}
	e := Event{Parent: parent, Trace: trace, Queue: &queueMS, Strategy: "direct", ID: rid, Key: k.ID, Project: k.Project, Revision: route.Revision, Outcome: "UNKNOWN"}
	if backlog.Load() > 10000 || save(e, ".started") != nil {
		storeErrors.Add(1)
		fail(w, 503, "storage_unavailable")
		return
	}
	admit := time.Now()
	status := 200
	if !held {
		status = reserve(rules, c, route, rid, parent, k.ID)
	}
	if status != 200 {
		os.Remove(dir + "/" + rid + ".started")
		if status == 429 {
			quotaDenied.Add(1)
			fail(w, 429, "quota_exhausted")
		} else {
			fail(w, 503, "quota_unavailable")
		}
		return
	}
	held = false
	ms := time.Since(admit).Milliseconds()
	e.Admission = &ms
	traceRoute(root, s.Version, route.Revision, queueMS, ms)
	e.Outcome = "FAILED"
	defer func() {
		if e.Outcome != "SUCCEEDED" && caller.Err() != nil {
			e.Outcome = "CANCELLED"
		}
		switch e.Outcome {
		case "SUCCEEDED":
			completed.Add(1)
		case "CANCELLED":
			cancelled.Add(1)
		default:
			failed.Add(1)
		}
		if e.Input == nil {
			unknown.Add(1)
		}
		e.Duration = time.Since(start).Milliseconds()
		if err := finish(e); err != nil {
			storeErrors.Add(1)
			log.Print("终态待恢复 ", rid)
		}
		traceOutcome(root, e.Outcome)
		log.Printf("request=%s trace=%s provider=%s result=%s duration_ms=%d queue_ms=%d admission_ms=%d upstream_status=%d revision=%d", rid, trace, route.Provider, e.Outcome, e.Duration, queueMS, ms, e.Status, route.Revision)
	}()
	if route.Provider == "mock" && len(s.Rules) > 0 {
		e.Strategy = rules.Strategy
		i, done := pool.selectNode(rules, c)
		if i < 0 {
			noReplica.Add(1)
			fail(w, 503, "no_replica")
			return
		}
		e.Replica = i + 1
		defer func() { done(outcome) }()
		req.URL, _ = req.URL.Parse(urls[i])
		w.Header().Set("X-Replica", fmt.Sprint(i+1))
	}
	child, endCall := startCall(parent, "model.chat")
	req.Header.Set("traceparent", child)
	defer func() { endCall(e.Outcome == "SUCCEEDED") }()
	sentAt := time.Now()
	defer func() {
		if caller.Err() != nil && outcome != healthy {
			outcome = neutral
		}
	}()
	resp, err := upstream.Do(req)
	if err != nil {
		outcome = fault
		log.Printf("provider=%s transport=%T", route.Provider, err)
		if errors.Is(err, context.DeadlineExceeded) {
			fail(w, 504, "upstream_timeout")
		} else {
			fail(w, 502, "upstream_error")
		}
		return
	}
	defer resp.Body.Close()
	headerMS := time.Since(sentAt).Milliseconds()
	observeHeader(headerMS)
	e.Header = &headerMS
	e.Status = resp.StatusCode
	if resp.StatusCode >= 500 {
		outcome = fault
	}
	if resp.StatusCode == 429 {
		outcome = limited
	}
	if resp.StatusCode != 200 {
		log.Printf("provider=%s upstream_status=%d", route.Provider, resp.StatusCode)
		if resp.StatusCode == 429 {
			fail(w, 429, "upstream_rate_limited")
		} else {
			fail(w, 502, "upstream_error")
		}
		return
	}
	var capture []byte
	// 检查通过前不向客户端提交任何响应字节，仍保留供应商已产生的用量。
	if route.Inspect {
		raw, readErr := io.ReadAll(io.LimitReader(resp.Body, (2<<20)+1))
		if readErr != nil || len(raw) > 2<<20 {
			fail(w, 502, "unchecked_output")
			return
		}
		if unsafeOutput(raw) {
			_, _, _ = normalize(raw, &e, start)
			risk(k.Project, rid, "OUTPUT", "BLOCK")
			fail(w, 403, "unsafe_output")
			return
		}
		resp.Body = io.NopCloser(bytes.NewReader(raw))
	}
	sent, success := proxy(w, resp, c, &e, start, &capture)
	outcome = fault
	if success {
		outcome = healthy
		e.Outcome = "SUCCEEDED"
		observeSuccess(route, c.Stream, e.First, sentAt.Sub(start).Milliseconds(), time.Since(sentAt).Milliseconds())
		if cacheable && !volatileQuestion.MatchString(c.Messages[0].Content) && !contamination.MatchString(c.Messages[0].Content) {
			a := remember(ck, route, e, capture)
			if contamination.Match(capture) {
				w.Header().Set("X-Cache-Quarantine", "1")
			}
			rememberShared(deadline, ck, a)
			if probe.scope != "" {
				vectors.store(probe, a)
			}
		}
	} else if !sent {
		fail(w, 502, "upstream_error")
	}
}
func metrics(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4")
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
		"release_errors_total":           releaseErrors.Load(),
		"usage_started":                  inProgress.Load(),
		"usage_isolated":                 isolated.Load(),
		"usage_oldest_seconds":           oldestReady.Load(),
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
	go func() {
		for {
			replay()
			time.Sleep(400 * time.Millisecond)
		}
	}()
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
	go func() {
		for {
			refresh()
			delay := 2 * time.Second
			if s := current.Load(); s == nil || s.Until-time.Now().Unix() < 6 {
				delay = 750 * time.Millisecond
			}
			time.Sleep(delay)
		}
	}()
	mux.HandleFunc("GET /ready", ready)
	mux.HandleFunc("GET /internal/nodes", nodes)
	mux.HandleFunc("GET /internal/vectors", vectorStatus)
	if !openAIWorkspace() {
		mux.HandleFunc("POST /internal/experiment", experiment)
	}
	mux.HandleFunc("GET /metrics", metrics)
	mux.HandleFunc("GET /v1/models", infer)
	mux.HandleFunc("GET /v1/requests/{id}", requestReceipt)
	mux.HandleFunc("POST /v1/memory", memory)
	mux.HandleFunc("DELETE /v1/memory", memory)
	mux.HandleFunc("POST /v1/chat/completions", infer)
	server := http.Server{Addr: addr, Handler: mux, ReadTimeout: 5 * time.Second, WriteTimeout: 35 * time.Second, IdleTimeout: 30 * time.Second}
	if err := serveGateway(&server); err != nil {
		log.Fatal(err)
	}
}
