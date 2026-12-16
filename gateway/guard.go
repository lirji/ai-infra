package main

import (
	"encoding/json"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
)

var sensitive = regexp.MustCompile(`(?i)(?:sk-|nx_)[a-z0-9_-]{12,}|[a-z0-9_.+-]+@[a-z0-9.-]+\.[a-z]{2,}|[0-9]{17}[0-9x]|[0-9](?:[ -]?[0-9]){12,18}|(?:\+?86[ -]?)?1[3-9][0-9][ -]?[0-9]{4}[ -]?[0-9]{4}`)
var guardId = regexp.MustCompile(`^[a-zA-Z0-9._:-]{1,128}$`)
var lostRisks atomic.Int64

// 日志只保留决策元数据。审计服务不可用时保留拒绝结果和丢失计数。
func risk(p int, rid, kind, action string) {
	b, _ := json.Marshal(map[string]any{"project": p, "request": rid, "kind": kind, "action": action})
	if internal("gateway-risk", b, nil) != 200 {
		lostRisks.Add(1)
	}
}
func cloudProvider(provider string) bool {
	switch provider {
	case "mock", "ollama", "vllm", "sglang":
		return false
	}
	return true
}
func (r Route) permitsModel() bool {
	return !r.Disabled && (r.AllowedModels == "" || strings.Contains(","+r.AllowedModels+",", ","+r.Model+","))
}

// 对所有即将外发的消息做处理，包含模板和检索后注入的消息。
func (r Route) screen(messages []Message) (string, string) {
	if r.GuardVersion == 0 {
		return "", ""
	}
	if r.DenyCloud && cloudProvider(r.Provider) {
		return "OUTBOUND", "BLOCK"
	}
	found := false
	for i, m := range messages {
		view := inspected(m.Content)
		if r.Injection && contamination.MatchString(view) {
			return "INJECTION", "BLOCK"
		}
		if sensitive.MatchString(view) {
			found = true
			if r.Privacy == "MASK" {
				messages[i].Content = maskSegments(m.Content, view)
			}
		}
	}
	if found {
		return "PII", r.Privacy
	}
	return "", ""
}
func screenInput(w http.ResponseWriter, r Route, id string, messages []Message) bool {
	kind, action := r.screen(messages)
	if kind != "" {
		risk(r.Project, id, kind, action)
	}
	if action == "BLOCK" {
		fail(w, 403, "guard_denied")
		return false
	}
	return true
}

// 占位早于生成和付费向量调用。重复提交返回原请求编号，不重放 SSE 或历史正文。
func claimTicket(w http.ResponseWriter, h http.Header, r Route, k Key, id string, fingerprints ...string) bool {
	key := h.Get("Idempotency-Key")
	if len(h.Values("Idempotency-Key")) == 0 && r.KeyRPM == 0 && r.ModelRPM == 0 && r.GuardVersion == 0 {
		return true
	}
	if len(h.Values("Idempotency-Key")) > 1 || len(h.Values("Idempotency-Key")) > 0 && !guardId.MatchString(key) {
		fail(w, 400, "invalid_idempotency_key")
		return false
	}
	digest := hashText("request/" + id)
	if key != "" {
		digest = hashText("idempotency/" + key)
	}
	ticket := map[string]any{"request": id, "project": k.Project, "owner": k.ID, "model": r.Model, "digest": digest, "version": r.GuardVersion}
	if key != "" && len(fingerprints) > 0 {
		ticket["fingerprint"] = fingerprints[0]
	}
	b, _ := json.Marshal(ticket)
	var reply struct{ State, Original string }
	if internal("gateway-ticket", b, &reply) != 200 {
		fail(w, 503, "guard_unavailable")
		return false
	}
	switch reply.State {
	case "OK":
		return true
	case "LIMIT":
		w.Header().Set("Retry-After", "60")
		risk(k.Project, id, "LIMIT", "BLOCK")
		fail(w, 429, "model_or_key_limit")
	case "DUPLICATE", "MISMATCH":
		w.Header().Set("X-Original-Request-Id", reply.Original)
		risk(k.Project, id, "DUPLICATE", "BLOCK")
		if reply.State == "MISMATCH" {
			fail(w, 409, "idempotency_conflict")
		} else {
			fail(w, 409, "duplicate_request")
		}
	default:
		fail(w, 503, "guard_unavailable")
	}
	return false
}

// 对 JSON 解码后的字符串递归检测，覆盖转义字符、工具参数及附加字段。
func unsafeOutput(raw []byte) bool {
	var value any
	if json.Unmarshal(raw, &value) != nil {
		return true
	}
	var check func(any) bool
	check = func(x any) bool {
		switch v := x.(type) {
		case string:
			v = inspected(v)
			return sensitive.MatchString(v) || contamination.MatchString(v)
		case []any:
			for _, a := range v {
				if check(a) {
					return true
				}
			}
		case map[string]any:
			for k, a := range v {
				if check(k) || check(a) {
					return true
				}
			}
		}
		return false
	}
	return check(value)
}

var receiptID = regexp.MustCompile("^[a-fA-F0-9]{8}(-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}$")

// 使用原项目凭证查询已知状态，不返回提示词、答案或内部凭证。
func requestReceipt(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	s := current.Load()
	if s == nil || s.Until <= time.Now().Unix() {
		fail(w, 503, "policy_unavailable")
		return
	}
	k, _, ok := resolve(s, r.Header.Get("Authorization"))
	if !ok {
		fail(w, 401, "invalid_key")
		return
	}
	if hint := r.Header.Get("X-Expected-Project"); hint != "" && hint != strconv.Itoa(k.Project) {
		fail(w, 403, "scope_denied")
		return
	}
	id := r.PathValue("id")
	lookup := map[string]any{"owner": k.ID, "project": k.Project}
	if id == "by-key" {
		key := r.Header.Get("Idempotency-Key")
		if len(r.Header.Values("Idempotency-Key")) != 1 || !guardId.MatchString(key) {
			fail(w, 400, "invalid_idempotency_key")
			return
		}
		lookup["digest"] = hashText("idempotency/" + key)
	} else if receiptID.MatchString(id) {
		lookup["request"] = id
	} else {
		fail(w, 400, "invalid_request")
		return
	}
	b, _ := json.Marshal(lookup)
	var reply map[string]any
	switch internal("gateway-receipt", b, &reply) {
	case 200:
		writeJSON(w, 200, reply)
	case 404:
		fail(w, 404, "request_not_found")
	default:
		fail(w, 503, "receipt_unavailable")
	}
}
