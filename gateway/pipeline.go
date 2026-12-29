package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"slices"
	"time"

	"go.opentelemetry.io/otel/trace"
)

// 单次请求的不可变上下文。分阶段传递授权结果，避免复制整个可变请求状态。
type inference struct {
	w                   http.ResponseWriter
	r                   *http.Request
	id, parent, traceID string
	root                trace.Span
	start               time.Time
	caller              context.Context
}

func (h *inference) validate() {
	w, r, start := h.w, h.r, h.start
	s := current.Load()
	if s == nil || s.Until <= start.Unix() {
		fail(w, 503, errPolicyUnavailable)
		return
	}
	k, route, ok := authorize(r, s)
	if !ok {
		fail(w, 401, errInvalidKey)
		return
	}
	if hint := r.Header.Get("X-Expected-Project"); hint != "" && hint != fmt.Sprint(k.Project) {
		fail(w, 403, "scope_denied")
		return
	}
	if r.URL.Path == "/v1/models" || r.URL.Path == "/v1/capabilities" {
		if !route.permitsModel() || (openAIWorkspace() && route.Provider != "openai") {
			writeJSON(w, 200, map[string]any{"object": "list", "data": []any{}})
			return
		}
		models := modelList()
		if route.servesGPT(route.Model) {
			models = append(models, map[string]string{"id": route.Model, "object": "model"})
		}
		if task := capability(route); task != "" {
			models = []map[string]string{{"id": task, "object": "model"}}
		}
		if r.URL.Path == "/v1/capabilities" {
			w.Header().Set("Cache-Control", "private, no-store")
			writeJSON(w, 200, map[string]any{"object": "list", "revision": route.Revision, "data": describeCapabilities(route, models)})
			return
		}
		writeJSON(w, 200, map[string]any{"object": "list", "data": models})
		return
	}

	task := capability(route)
	limit := bodyLimit(task)
	raw, err := io.ReadAll(http.MaxBytesReader(w, r.Body, limit))
	if err != nil {
		fail(w, 413, "payload_too_large")
		return
	}
	var c Chat
	var valid bool
	if task != "" {
		c, valid = parseTask(task, r.URL.Path, r.Header.Get("Content-Type"), raw)
	} else {
		c, valid = parseChat(raw)
	}
	if !valid {
		fail(w, 400, errInvalidRequest)
		return
	}
	if task == "" && !slices.Contains(chatAliases, c.Model) && !supportedGPT(c.Model) {
		fail(w, 404, "model_not_found")
		return
	}
	// 读取慢请求体后重新取授权，避免跨越吊销窗口。
	s = current.Load()
	if s.Until <= time.Now().Unix() {
		fail(w, 503, errPolicyUnavailable)
		return
	}
	k, route, ok = authorize(r, s)
	if !ok {
		fail(w, 401, errInvalidKey)
		return
	}
	// 提前拒绝备用副本，避免产生计费预留或自动摘要。
	if openAIWorkspace() && !budgetOwner() {
		fail(w, 503, "budget_owner_inactive")
		return
	}
	if hint := r.Header.Get("X-Expected-Project"); hint != "" && hint != fmt.Sprint(k.Project) {
		fail(w, 403, "scope_denied")
		return
	}
	if !c.taskAllowed(r, route) {
		fail(w, 403, "capability_denied")
		return
	}
	if !c.checkBusiness(w, r, route, k) {
		return
	}
	h.prepare(s, k, route, c)
}

// 上下文准备可能使用摘要，须先占位且在准备后复核授权。
func (h *inference) prepare(s *Snapshot, k Key, route Route, c Chat) {
	w, r, rid := h.w, h.r, h.id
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
		fail(w, 400, errInvalidRequest)
		return
	}
	if openAIWorkspace() && route.Provider != "openai" {
		fail(w, 403, errProviderDisabled)
		return
	}
	h.routeRequest(s, k, route, c, preparing, requestHash)
}

// 路由、模板与决策记录使用同一策略快照。
func (h *inference) routeRequest(s *Snapshot, k Key, route Route, c Chat, preparing bool, requestHash string) {
	w, r, rid, trace, start := h.w, h.r, h.id, h.traceID, h.start
	bindNode(w, s)
	auto := r.Header.Get("X-Nexus-Route") == "auto"
	policy := s.strategies[k.Project]
	// 自动摘要在前置占位之后可能改变分类。有限流的请求固定在已计数的原模型上。
	original := route
	route, d := plan(policy, route, c, auto && !(preparing && route.ModelRPM > 0))
	if policy.pilot != nil && !(preparing && route.ModelRPM > 0) {
		if _, scored := policy.Scores[d.Category]; scored {
			if eligible, economy := policy.pilot.suggest(original, c, d.Category, auto); eligible {
				shadowEligible.Add(1)
				if economy {
					shadowEconomy.Add(1)
				}
			}
		}
	}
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
		if durableDecisions() {
			draft := decisionReceipt{Version: 1, ID: rid, Project: k.Project, Revision: route.Revision, Model: route.Model, Node: nodeName(), Trace: trace, Decision: d, Created: start.UTC()}
			if err := draft.begin(); err != nil {
				lostDecisions.Add(1)
				fail(w, 503, "decision_storage_unavailable")
				return
			}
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
	w.Header().Set("X-Nexus-Project", fmt.Sprint(k.Project))
	w.Header().Set("X-Nexus-Model", route.Model)
	w.Header().Set("X-Route-Revision", fmt.Sprint(route.Revision))
	h.schedule(s, k, route, c, policy, d)
}

// 从排队到缓存回填都持有准入名额，所有提前退出都成对释放。
func (h *inference) schedule(s *Snapshot, k Key, route Route, c Chat, policy strategy, d decision) {
	w, r, rid, parent, trace, deadline := h.w, h.r, h.id, h.parent, h.traceID, h.r.Context()
	queued := time.Now()
	rules := s.rules(k.Project)
	queueDone := startStage(parent, "gateway.queue")
	admitted := gate.admit(r.Context(), rules, c)
	queueDone(admitted)
	if !admitted {
		w.Header().Set("Retry-After", "1")
		fail(w, 429, errConcurrency)
		return
	}
	defer gate.leave(rules)
	queueMS := time.Since(queued).Milliseconds()
	if s.Until <= time.Now().Unix() || !k.Expires.After(time.Now()) || current.Load().Version != s.Version {
		fail(w, 503, errPolicyUnavailable)
		return
	}
	mode := r.Header.Get("X-Nexus-Cache")
	cacheable := !c.extended() && !route.Inspect && (mode == "semantic" || mode == "vector") && !c.Stream && len(c.Messages) == 1 && c.Messages[0].Role == "user" && (route.Provider == "mock" || route.Provider == "openai")
	var ck cacheKey
	var probe probeVector
	e := Event{Parent: parent, Trace: trace, Queue: &queueMS, Strategy: "direct", ID: rid, Key: k.ID, Project: k.Project, Revision: route.Revision, Outcome: "UNKNOWN"}
	life := requestLife{event: &e}
	defer life.abandon()
	denied := false
	admitEmbedding := func() bool {
		denied = !life.admit(w, rules, c, route)
		return !denied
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
			fail(w, 503, errPolicyUnavailable)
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
				fail(w, 503, errPolicyUnavailable)
				return
			}
			if ok {
				warmLocal(ck, a)
				rememberShared(deadline, ck, a)
				w.Header().Set("X-Cache-Source", "pgvector")
				if life.pending {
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
	h.dispatch(s, k, route, c, rules, &life, cacheTarget{cacheable, ck, probe})
}

type cacheTarget struct {
	enabled bool
	key     cacheKey
	probe   probeVector
}

// 在请求已构造、目标可用且预算确认后，进行唯一一次出站迁移。
func (h *inference) dispatch(s *Snapshot, k Key, route Route, c Chat, rules Rules, life *requestLife, cache cacheTarget) {
	w, r, deadline, root := h.w, h.r, h.r.Context(), h.root
	rid, trace, start, caller := h.id, h.traceID, h.start, h.caller
	e := life.event
	queueMS := *e.Queue

	ctx := r.Context()
	outcome := neutral
	if route.Provider != "mock" {
		release, busy := permit(route.Provider + "/" + route.Model)
		if busy {
			w.Header().Set("Retry-After", "1")
			fail(w, 429, errConcurrency)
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
		fail(w, 503, errProviderDisabled)
		return
	}
	if route.Provider == "mock" && len(s.Rules) > 0 {
		e.Strategy = rules.Strategy
		selection := c
		selection.Model = route.Model
		i, done := pool.selectNode(rules, selection)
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
	if c.Task != nil {
		c.Task.rewrite(req)
	}
	admit := time.Now()
	if !life.admit(w, rules, c, route) {
		return
	}
	if deadline.Err() != nil || current.Load().Version != s.Version || s.Until <= time.Now().Unix() || !k.Expires.After(time.Now()) {
		fail(w, 503, errPolicyUnavailable)
		return
	}
	if err := life.dispatch(); err != nil {
		storeErrors.Add(1)
		fail(w, 503, errStorageUnavailable)
		return
	}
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
		if err := finish(*e); err != nil {
			storeErrors.Add(1)
			log.Print("终态待恢复 ", rid)
		}
		traceOutcome(root, e.Outcome)
		log.Printf("request=%s trace=%s provider=%s result=%s duration_ms=%d queue_ms=%d admission_ms=%d upstream_status=%d revision=%d", rid, trace, route.Provider, e.Outcome, e.Duration, queueMS, ms, e.Status, route.Revision)
	}()
	outcome = h.forward(req, route, k, c, e, cache)
}

// 只在本阶段调用供应商，读取失败时仍保留已知用量。
func (h *inference) forward(req *http.Request, route Route, k Key, c Chat, e *Event, cache cacheTarget) (outcome result) {
	w, parent, caller, start, rid, deadline := h.w, h.parent, h.caller, h.start, h.id, h.r.Context()
	cacheable, ck, probe := cache.enabled, cache.key, cache.probe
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
	if c.Task != nil && c.Model != "vision-default" {
		if sent, ok := c.taskReply(w, resp, e); !ok {
			if !sent {
				fail(w, 502, "invalid_capability_reply")
			}
			return fault
		}
		e.Outcome = "SUCCEEDED"
		return healthy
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
			_, _, _ = normalize(raw, e, start)
			risk(k.Project, rid, "OUTPUT", "BLOCK")
			fail(w, 403, "unsafe_output")
			return
		}
		resp.Body = io.NopCloser(bytes.NewReader(raw))
	}
	sent, success := proxy(w, resp, c, e, start, &capture)
	outcome = fault
	if success {
		outcome = healthy
		e.Outcome = "SUCCEEDED"
		observeSuccess(route, c.Stream, e.First, sentAt.Sub(start).Milliseconds(), time.Since(sentAt).Milliseconds())
		if cacheable && !volatileQuestion.MatchString(c.Messages[0].Content) && !contamination.MatchString(c.Messages[0].Content) {
			a := remember(ck, route, *e, capture)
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
	return
}
