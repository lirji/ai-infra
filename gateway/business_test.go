package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestBusinessChat(t *testing.T) {
	const prefix = `{"model":"chat-default","messages":[{"role":"system","content":"policy"},{"role":"user","content":[{"type":"text","text":"hello"}]}],`
	for _, fields := range []string{`"temperature":3`, `"top_p":-1`, `"max_tokens":1,"max_completion_tokens":2`, `"max_completion_tokens":0`, `"max_tokens":null`, `"endpoint":"x"`, `"response_format":{"type":"bogus"}`, `"tool_choice":"required"`, `"max_tokens":4096`} {
		if _, ok := parseChat([]byte(prefix + fields + "}")); ok {
			t.Fatal(fields)
		}
	}
	t.Setenv("NEXUS_MAX_OUTPUT_TOKENS", "4096")
	c, ok := parseChat([]byte(prefix + `"temperature":0,"top_p":0.8,"user":"tenant-A","max_completion_tokens":4096,"response_format":{"type":"json_object"}}`))
	if !ok || c.Max != 4096 || !c.extended() {
		t.Fatal(c)
	}
	req, err := request(context.Background(), Route{Provider: "mock", Model: "mock-chat"}, c)
	if err != nil {
		t.Fatal(err)
	}
	var body map[string]any
	if json.NewDecoder(req.Body).Decode(&body) != nil || body["user"] != nil || body["temperature"] != 0.0 || body["top_p"] != .8 || body["response_format"] == nil || body["model"] != "mock-chat" || body["max_tokens"] != 4096.0 {
		t.Fatal(body)
	}
	out, _, err := normalize([]byte(`{"model":"mock-chat","choices":[{"message":{"content":"ok"}}]}`), &Event{}, time.Now(), c.Model)
	if err != nil || !strings.Contains(string(out), `"model":"chat-default"`) {
		t.Fatal(string(out))
	}
}
func TestBusinessToolBoundary(t *testing.T) {
	const raw = `{"model":"chat-reasoning","messages":[{"role":"user","content":"hi"},{"role":"assistant","content":null,"tool_calls":[{"type":"function","id":"c1","function":{"name":"query","arguments":"{}"}}]},{"role":"tool","tool_call_id":"c1","content":"ok"}],"tools":[{"type":"function","function":{"name":"query","parameters":{"type":"object"}}}],"tool_choice":{"type":"function","function":{"name":"query"}},"parallel_tool_calls":false}`
	c, ok := parseChat([]byte(raw))
	if !ok || !strings.Contains(c.Messages[0].Content, "parameters") {
		t.Fatal(c)
	}
	for _, bad := range []string{strings.Replace(raw, `"tool_call_id":"c1"`, `"tool_call_id":"c2"`, 1), strings.Replace(raw, "function", "computer", 1), strings.Replace(raw, "{}", "bad", 1)} {
		if _, ok := parseChat([]byte(bad)); ok {
			t.Fatal(bad)
		}
	}
	for _, header := range []string{"X-Nexus-Context", "X-Nexus-Prompt"} {
		w := httptest.NewRecorder()
		r := httptest.NewRequest(http.MethodPost, "/", nil)
		r.Header.Set(header, "active")
		if c.checkBusiness(w, r, Route{Provider: "mock"}, Key{}) || w.Code != 400 {
			t.Fatal(header)
		}
	}
	c, ok = parseChat([]byte(strings.Replace(raw, "hi", "person@example.org", 1)))
	if !ok || c.checkBusiness(httptest.NewRecorder(), httptest.NewRequest("POST", "/", nil), Route{Provider: "mock", GuardVersion: 1, Privacy: "MASK"}, Key{}) {
		t.Fatal("structured mask bypass")
	}
}

func TestBackgroundAndTaskIsolation(t *testing.T) {
	t.Setenv("NEXUS_BACKGROUND_PROJECTS", "10, 2")
	if backgroundProject(1) || !backgroundProject(2) || !backgroundProject(10) {
		t.Fatal("project class")
	}
	for _, raw := range []string{`{"model":"embedding-default","Input":"text"}`, `{"model":"embedding-default","input":"x","input":"y"}`} {
		if _, ok := parseTask("embedding-default", "/v1/embeddings", "application/json", []byte(raw)); ok {
			t.Fatal(raw)
		}
	}
}

func TestPinnedGPT(t *testing.T) {
	t.Setenv("NEXUS_PROVIDER", "openai")
	t.Setenv("NEXUS_LIVE", "1")
	route := Route{Provider: "openai", Project: 1, Model: "gpt-4.1"}
	chat := Chat{Model: "gpt-4.1"}
	req := httptest.NewRequest("POST", "/v1/chat/completions", nil)
	check := func(r Route, want bool) {
		t.Helper()
		w := httptest.NewRecorder()
		if chat.checkBusiness(w, req, r, Key{}) != want || !want && (w.Code != 403 || !strings.Contains(w.Body.String(), "model_binding_mismatch")) {
			t.Fatal(r, w.Code, w.Body.String())
		}
	}
	check(route, true)
	for _, r := range []Route{
		{Provider: "openai", Project: 1, Model: "gpt-4.1-mini"},
		{Provider: "mock", Project: 1, Model: "gpt-4.1"},
		{Provider: "openai", Project: 2, Model: "gpt-4.1"},
		{Provider: "openai", Project: 1, Model: "gpt-4.1", Disabled: true},
	} {
		check(r, false)
	}
	req.Header.Set("X-Nexus-Route", "auto")
	check(route, false)
	req.Header.Del("X-Nexus-Route")
	t.Setenv("NEXUS_LIVE", "0")
	check(route, false)
}

// 验证发现、解析和出站请求使用同一部署，仅构造 HTTP 消息，不发送给供应商。
func TestPinnedGPTDiscoveryAndWire(t *testing.T) {
	t.Setenv("NEXUS_PROVIDER", "openai")
	t.Setenv("NEXUS_LIVE", "1")
	t.Setenv("NEXUS_WORKSPACE", "")
	t.Setenv("NEXUS_OWNER_FILE", "")
	t.Setenv("NEXUS_OPENAI_KEY_FILE", "")
	t.Setenv("OPENAI_API_KEY", "fixture")
	for _, model := range []string{"gpt-4.1", "gpt-4.1-mini"} {
		fixture(t, "openai", model)
		req := httptest.NewRequest("GET", "/v1/models", nil)
		req.Header.Set("Authorization", "Bearer test")
		w := httptest.NewRecorder()
		infer(w, req)
		var list struct{ Data []struct{ ID string } }
		if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &list) != nil {
			t.Fatal(w.Code)
		}
		found := false
		for _, entry := range list.Data {
			if supportedGPT(entry.ID) && entry.ID != model {
				t.Fatal("发现未发布的模型", entry.ID)
			}
			if entry.ID == model {
				found = true
			}
		}
		if !found {
			t.Fatal("未发现项目绑定型号", model)
		}
		chat, ok := parseChat([]byte(`{"model":"` + model + `","messages":[{"role":"user","content":"test"}],"max_tokens":16,"stream":true}`))
		if !ok {
			t.Fatal("GPT 请求解析失败")
		}
		upstreamRequest, err := request(context.Background(), current.Load().Routes[0], chat)
		if err != nil {
			t.Fatal(err)
		}
		var payload map[string]any
		if upstreamRequest.URL.Host != "api.openai.com" || json.NewDecoder(upstreamRequest.Body).Decode(&payload) != nil || payload["model"] != model || payload["max_completion_tokens"] != 16.0 || payload["stream"] != true {
			t.Fatal("GPT 出站请求与部署不一致")
		}
		upstreamRequest.Body.Close()
	}
}
