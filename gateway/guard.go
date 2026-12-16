package main

import (
	"encoding/json"
	"net/http"
	"regexp"
	"strings"
	"sync/atomic"
)

var sensitive = regexp.MustCompile(`(?i)(?:sk-|nx_)[a-z0-9_-]{12,}|[a-z0-9_.+-]+@[a-z0-9.-]+\.[a-z]{2,}|[0-9]{17}[0-9x]|[0-9](?:[ -]?[0-9]){12,18}|(?:\+?86[ -]?)?1[3-9][0-9]{9}`)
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
	return r.AllowedModels == "" || strings.Contains(","+r.AllowedModels+",", ","+r.Model+",")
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
		if r.Injection && contamination.MatchString(m.Content) {
			return "INJECTION", "BLOCK"
		}
		if sensitive.MatchString(m.Content) {
			found = true
			if r.Privacy == "MASK" {
				messages[i].Content = sensitive.ReplaceAllString(m.Content, "[已脱敏]")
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
func claimTicket(w http.ResponseWriter, h http.Header, r Route, k Key, id string) bool {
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
	b, _ := json.Marshal(map[string]any{"request": id, "project": k.Project, "owner": k.ID, "model": r.Model, "digest": digest, "version": r.GuardVersion})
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
	case "DUPLICATE":
		w.Header().Set("X-Original-Request-Id", reply.Original)
		risk(k.Project, id, "DUPLICATE", "BLOCK")
		fail(w, 409, "duplicate_request")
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
