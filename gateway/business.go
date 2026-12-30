package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

// 别名仅指向本项目已发布的部署。需要不同模型时由应用选择不同项目密钥。
var chatAliases = []string{alias, "chat-default", "chat-fast", "chat-standard", "chat-reasoning", "chat-judge"}
var functionName = regexp.MustCompile("^[a-zA-Z0-9_-]{1,64}$")

func modelList() []map[string]string {
	list := make([]map[string]string, 0, len(chatAliases))
	for _, name := range chatAliases {
		list = append(list, map[string]string{"id": name, "object": "model"})
	}
	return list
}

type functionSpec struct {
	Name        string         `json:"name"`
	Description string         `json:"description,omitempty"`
	Parameters  map[string]any `json:"parameters,omitempty"`
	Strict      *bool          `json:"strict,omitempty"`
}
type toolSpec struct {
	Type     string       `json:"type"`
	Function functionSpec `json:"function"`
}
type toolCall struct {
	ID       string `json:"id"`
	Type     string `json:"type"`
	Function struct {
		Name      string `json:"name"`
		Arguments string `json:"arguments"`
	} `json:"function"`
}
type chatFormat struct {
	Type   string `json:"type"`
	Schema *struct {
		Name        string         `json:"name"`
		Description string         `json:"description,omitempty"`
		Strict      *bool          `json:"strict,omitempty"`
		Schema      map[string]any `json:"schema"`
	} `json:"json_schema,omitempty"`
}
type wireMessage struct {
	Role    string          `json:"role"`
	Content json.RawMessage `json:"content,omitempty"`
	Name    string          `json:"name,omitempty"`
	Calls   []toolCall      `json:"tool_calls,omitempty"`
	CallID  string          `json:"tool_call_id,omitempty"`
}
type generation struct {
	Temperature *float64        `json:"temperature,omitempty"`
	TopP        *float64        `json:"top_p,omitempty"`
	User        string          `json:"user,omitempty"`
	Format      *chatFormat     `json:"response_format,omitempty"`
	Tools       []toolSpec      `json:"tools,omitempty"`
	Choice      json.RawMessage `json:"tool_choice,omitempty"`
	Parallel    *bool           `json:"parallel_tool_calls,omitempty"`
}

func strictJSON(raw []byte, out any) bool {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	dec.UseNumber()
	return dec.Decode(out) == nil && dec.Decode(new(any)) == io.EOF
}
func (g generation) valid() bool {
	if g.Temperature != nil && (*g.Temperature < 0 || *g.Temperature > 2) || g.TopP != nil && (*g.TopP < 0 || *g.TopP > 1) || len(g.User) > 128 || len(g.Tools) > 64 {
		return false
	}
	if f := g.Format; f != nil {
		switch f.Type {
		case "text", "json_object":
			if f.Schema != nil {
				return false
			}
		case "json_schema":
			if f.Schema == nil || !functionName.MatchString(f.Schema.Name) || len(f.Schema.Schema) == 0 {
				return false
			}
		default:
			return false
		}
	}
	names := map[string]bool{}
	for _, tool := range g.Tools {
		name := tool.Function.Name
		if tool.Type != "function" || !functionName.MatchString(name) || names[name] {
			return false
		}
		names[name] = true
	}
	if len(names) == 0 && (g.Parallel != nil || g.Choice != nil) {
		return false
	}
	if g.Choice != nil {
		var named struct {
			Type     string
			Function struct{ Name string }
		}
		switch string(g.Choice) {
		case `"none"`, `"auto"`, `"required"`:
		default:
			return strictJSON(g.Choice, &named) && named.Type == "function" && names[named.Function.Name]
		}
	}
	return true
}

// SDK 允许文本块数组。只拼合文本，图片和音频须通过独立的多模态入口。
func messageText(raw json.RawMessage) (string, bool) {
	var text string
	if len(raw) == 0 || json.Unmarshal(raw, &text) == nil {
		return text, true
	}
	var parts []struct {
		Type string `json:"type"`
		Text string `json:"text"`
	}
	if !strictJSON(raw, &parts) {
		return "", false
	}
	var out strings.Builder
	for _, part := range parts {
		if part.Type != "text" {
			return "", false
		}
		out.WriteString(part.Text)
	}
	return out.String(), true
}

// 对工具调用与回执成对校验。投影用于上下文计数、准入和内容筛查，原始结构仅用于出站。
func (c *Chat) project(messages []wireMessage) bool {
	pending, seen := map[string]bool{}, map[string]bool{}
	structured := len(c.Tools) > 0 || c.Format != nil
	for _, m := range messages {
		text, ok := messageText(m.Content)
		if !ok || m.Name != "" && !functionName.MatchString(m.Name) || len(m.Calls) > 64 {
			return false
		}
		if m.Role == "tool" {
			if !pending[m.CallID] || len(m.Calls) > 0 || text == "" {
				return false
			}
			delete(pending, m.CallID)
		} else if len(pending) > 0 || m.CallID != "" || (m.Role != "user" && m.Role != "system" && m.Role != "assistant") || text == "" && len(m.Calls) == 0 {
			return false
		}
		for _, call := range m.Calls {
			if m.Role != "assistant" || call.Type != "function" || !guardId.MatchString(call.ID) || seen[call.ID] || !functionName.MatchString(call.Function.Name) || !json.Valid([]byte(call.Function.Arguments)) {
				return false
			}
			seen[call.ID] = true
			pending[call.ID] = true
		}
		if len(m.Calls) > 0 || m.Name != "" || m.CallID != "" {
			structured = true
		}
		c.Messages = append(c.Messages, Message{m.Role, text})
	}
	if len(pending) > 0 || len(messages) == 0 {
		return false
	}
	if structured {
		c.Wire = messages
		for i, m := range messages {
			c.Messages[i].Content = packed(m)
		}
		c.Messages[0].Content += packed(c.generation)
	}
	return true
}

func configuredLimit(key string, fallback, max int) int {
	if os.Getenv(key) == "" {
		return fallback
	}
	n, err := strconv.Atoi(os.Getenv(key))
	if err != nil || n < 1 || n > max {
		return 0
	}
	return n
}
func outputLimit() int { return configuredLimit("NEXUS_MAX_OUTPUT_TOKENS", 2048, 4096) }
func parseChat(raw []byte) (Chat, bool) {
	var in struct {
		Chat
		Messages   []wireMessage `json:"messages"`
		Completion *int          `json:"max_completion_tokens"`
	}
	var fields map[string]json.RawMessage
	if !strictJSON(raw, &in) || json.Unmarshal(raw, &fields) != nil || !in.valid() {
		return Chat{}, false
	}
	c := in.Chat
	if fields["max_completion_tokens"] != nil {
		if in.Completion == nil || fields["max_tokens"] != nil {
			return Chat{}, false
		}
		c.Max = *in.Completion
	} else if fields["max_tokens"] == nil {
		c.Max = 128
	}
	if c.Max < 1 || c.Max > outputLimit() || !c.project(in.Messages) {
		return Chat{}, false
	}
	return c, true
}
func (c Chat) extended() bool {
	return c.Model != alias || c.Wire != nil || c.User != "" || c.Temperature != nil || c.TopP != nil
}
func (c Chat) checkBusiness(w http.ResponseWriter, r *http.Request, route Route, k Key) bool {
	// 在摘要、缓存、预留和上游调用前校验。指定型号不接受自动换模。
	if supportedGPT(c.Model) && (!route.servesGPT(c.Model) || r.Header.Get("X-Nexus-Route") == "auto") {
		fail(w, 403, "model_binding_mismatch")
		return false
	}
	if !c.extended() {
		return true
	}
	if !allowsExtended(route) {
		fail(w, 400, "unsupported_model_capability")
		return false
	}
	if c.Wire != nil {
		// 禁止模板和历史裁剪拆开工具消息。结构化数据不能安全地按文本原地打码。
		if !slices.Contains([]string{"", "off"}, r.Header.Get("X-Nexus-Context")) || r.Header.Get("X-Nexus-Prompt") == "active" {
			fail(w, 400, "structured_context_conflict")
			return false
		}
		if route.GuardVersion > 0 && (route.Injection || route.Privacy == "BLOCK" || route.Privacy == "MASK") && unsafeOutput([]byte(packed([]any{c.Wire, c.generation}))) {
			fail(w, 403, "guard_denied")
			return false
		}
	}
	if c.User != "" {
		w.Header().Set("X-Client-Tag", hashText(k.ID + "/user/" + c.User)[:20])
	}
	return true
}
func (c Chat) applyGeneration(body map[string]any) {
	if c.Wire != nil {
		body["messages"] = c.Wire
	}
	if c.Temperature != nil {
		body["temperature"] = *c.Temperature
	}
	if c.TopP != nil {
		body["top_p"] = *c.TopP
	}
	if c.Format != nil {
		body["response_format"] = c.Format
	}
	if len(c.Tools) > 0 {
		body["tools"] = c.Tools
	}
	if c.Choice != nil {
		body["tool_choice"] = c.Choice
	}
	if c.Parallel != nil {
		body["parallel_tool_calls"] = *c.Parallel
	}
	// user 仅在项目内归因，禁止携带到外部供应商。
}

// 探测与请求校验共用限制，不能暴露部署名和上游地址。
func allowsExtended(route Route) bool {
	return route.Provider == "mock" || openAIWorkspace() || route.Provider == "ollama" || route.Provider == "vllm" || route.Provider == "sglang"
}

func bodyLimit(task string) int64 {
	if task == "asr-default" || task == "vision-default" {
		return 8 << 20
	}
	return 64 << 10
}

func describeCapabilities(route Route, models []map[string]string) []map[string]any {
	result := make([]map[string]any, 0, len(models))
	task := capability(route)
	for _, model := range models {
		item := map[string]any{"id": model["id"], "task": strings.TrimSuffix(task, "-default"), "maxBodyBytes": bodyLimit(task), "stream": false, "tools": false}
		if task == "" {
			if !allowsExtended(route) && model["id"] != alias {
				continue
			}
			item["task"] = "chat"
			item["protocolVersion"] = 1
			item["stream"] = !route.Inspect && !route.NoStream
			item["tools"] = allowsExtended(route)
			item["maxUserBytes"] = 128
			limit := outputLimit()
			if route.Provider == "openai" && !openAIWorkspace() {
				limit = min(limit, 32)
			}
			item["maxOutputTokens"] = limit
		}
		result = append(result, item)
	}
	return result
}
