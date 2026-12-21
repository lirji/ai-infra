package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strings"
	"sync/atomic"
	"time"
)

const alias = "nexus-chat"

type Message struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}
type Chat struct {
	Task *localTask `json:"-"`
	generation
	Wire     []wireMessage `json:"-"`
	Model    string        `json:"model"`
	Messages []Message     `json:"messages"`
	Max      int           `json:"max_tokens"`
	Stream   bool          `json:"stream"`
	Options  struct {
		Include bool `json:"include_usage"`
	} `json:"stream_options"`
}

var upstream = &http.Client{Transport: &http.Transport{Proxy: http.ProxyFromEnvironment, MaxConnsPerHost: 16, ResponseHeaderTimeout: 3 * time.Second, IdleConnTimeout: 30 * time.Second}, CheckRedirect: noRedirect}
var mockURL = "http://127.0.0.1:19103/v1/chat/completions"
var paid atomic.Int64
var channelCursor atomic.Uint64
var modelName = regexp.MustCompile("^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")

// 兼容渠道只能走固定 HTTPS 目的地和显式配置的模型，池内选择发生在出站之前。
var compatible = map[string]string{
	"deepseek":  "https://api.deepseek.com/chat/completions",
	"gemini":    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
	"anthropic": "https://api.anthropic.com/v1/chat/completions",
}

func account(provider string) string {
	prefix := strings.ToUpper(provider)
	keys := []string{}
	for _, suffix := range []string{"_API_KEY", "_API_KEY_2", "_API_KEY_3"} {
		if candidate := os.Getenv(prefix + suffix); candidate != "" {
			keys = append(keys, candidate)
		}
	}
	if len(keys) == 0 {
		return ""
	}
	return keys[(channelCursor.Add(1)-1)%uint64(len(keys))]
}

var bailianHost = regexp.MustCompile("^[a-zA-Z0-9-]+[.][a-z0-9-]+[.]maas[.]aliyuncs[.]com$")

// 真实出口仅面向显式开启的渠道，自动冒烟限制固定短句，手动调试限制单条短消息。默认启动不注入真实凭证。
// 单独的供应商冒烟仍限制两次。真实工作区按项目预算、权限和最大输出准入。
func openAIWorkspace() bool {
	return os.Getenv("NEXUS_PROVIDER") == "openai" && os.Getenv("NEXUS_LIVE") == "1"
}
func withinInputLimit(c Chat) bool {
	size := 0
	for _, m := range c.Messages {
		size += len(m.Content)
	}
	return size <= configuredLimit("NEXUS_MAX_INPUT_BYTES", 16384, 61440)
}

// 供应商适配器只负责协议差异。身份、预算和冒烟上限由统一出口约束。
type providerAdapter func(Route, Chat, map[string]any) (endpoint, key string)

var cloudAdapters = map[string]providerAdapter{
	"openai": openAIAdapter, "bailian": bailianAdapter,
	"deepseek": compatibleAdapter, "gemini": compatibleAdapter, "anthropic": compatibleAdapter,
}

// 显式 GPT 型号与 OpenAI 出口共用白名单，不能通过请求体增加可用模型。
func supportedGPT(model string) bool {
	return model == "gpt-4.1" || model == "gpt-4.1-mini"
}

// 只允许命中项目当前密钥对应的发布版本。禁止通过显式型号跳过灰度分桶。
func (r Route) servesGPT(model string) bool {
	return supportedGPT(model) && openAIWorkspace() && r.Provider == "openai" &&
		r.Model == model && (r.Project == 1 || r.Project > 2) && r.permitsModel()
}

func openAIAdapter(r Route, c Chat, body map[string]any) (string, string) {
	if !budgetOwner() || !supportedGPT(r.Model) {
		return "", ""
	}
	delete(body, "max_tokens")
	body["max_completion_tokens"] = c.Max
	return "https://api.openai.com/v1/chat/completions", openAIKey()
}
func compatibleAdapter(r Route, c Chat, _ map[string]any) (string, string) {
	if !modelName.MatchString(r.Model) || os.Getenv(strings.ToUpper(r.Provider)+"_MODEL") != r.Model || c.Stream {
		return "", ""
	}
	return compatible[r.Provider], account(r.Provider)
}
func bailianAdapter(r Route, _ Chat, _ map[string]any) (string, string) {
	u, err := url.Parse(os.Getenv("BAILIAN_BASE_URL"))
	if r.Model != "qwen-plus" || err != nil || u.Scheme != "https" || u.User != nil || u.Path != "/compatible-mode/v1" || u.Host != u.Hostname() || !bailianHost.MatchString(u.Host) {
		return "", ""
	}
	return "https://" + u.Host + "/compatible-mode/v1/chat/completions", os.Getenv("DASHSCOPE_API_KEY")
}

func request(ctx context.Context, r Route, c Chat) (*http.Request, error) {
	body := map[string]any{"messages": c.Messages, "model": r.Model, "stream": c.Stream, "max_tokens": c.Max}
	if c.Stream {
		body["stream_options"] = map[string]bool{"include_usage": true}
	}
	c.applyGeneration(body)
	endpoint, key := mockURL, ""
	denied := errors.New("真实渠道未开启或超出冒烟范围")
	if port, local := map[string]string{"ollama": "19111", "vllm": "19112", "sglang": "19113"}[r.Provider]; local {
		primary := r
		primary.Provider = os.Getenv("NEXUS_PROVIDER")
		if (primary.Provider != r.Provider && alternateLocal(primary) != r.Provider) || r.Project != 1 {
			return nil, denied
		}
		endpoint = "http://127.0.0.1:" + port + "/v1/chat/completions"
	} else if r.Provider != "mock" {
		smoke := os.Getenv("NEXUS_SMOKE") == r.Provider && len(c.Messages) == 1 && c.Messages[0] == (Message{"user", "请只回复 OK"})
		manual := os.Getenv("NEXUS_PROVIDER") == r.Provider && len(c.Messages) == 1 && c.Messages[0].Role == "user" && len(c.Messages[0].Content) <= 512
		if openAIWorkspace() && r.Provider == "openai" && (r.Project == 1 || r.Project > 2) {
			manual = len(c.Messages) > 0 && len(c.Messages) <= 32
			if !manual || !withinInputLimit(c) || c.Max > outputLimit() {
				return nil, denied
			}
		} else if r.Project != 1 || c.Max > 32 || (!smoke && !manual) {
			return nil, denied
		}
		adapter, ok := cloudAdapters[r.Provider]
		if !ok {
			return nil, denied
		}
		endpoint, key = adapter(r, c, body)
		if endpoint == "" {
			return nil, denied
		}
		if key == "" || (!openAIWorkspace() && paid.Add(1) > 2) {
			return nil, denied
		}
	}
	b, err := json.Marshal(body)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, "POST", endpoint, bytes.NewReader(b))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	return req, nil
}
