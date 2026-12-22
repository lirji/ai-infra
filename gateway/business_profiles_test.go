package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"testing"
)

// 只编进测试二进制。对 GPT 适配器的出站报文做校验，另建无凭据的回环请求。
type profileTransport struct{ port uint16 }

func (p profileTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	defer req.Body.Close()
	body, err := io.ReadAll(req.Body)
	var payload map[string]any
	if err != nil || req.URL.String() != "https://api.openai.com/v1/chat/completions" ||
		req.Header.Get("Authorization") != "Bearer offline" || json.Unmarshal(body, &payload) != nil ||
		payload["model"] != "gpt-4.1" || payload["max_completion_tokens"] != 48.0 || payload["max_tokens"] != nil {
		return nil, fmt.Errorf("GPT 出站契约错误")
	}
	url := fmt.Sprintf("http://127.0.0.1:%d/v1/chat/completions", p.port)
	local, err := http.NewRequestWithContext(req.Context(), http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	local.Header.Set("Content-Type", "application/json")
	return (&http.Transport{DisableKeepAlives: true}).RoundTrip(local)
}

// 每个应用使用不同项目和版本，错误挂载不能靠相同的模型名称通过。
func TestBusinessProfiles(t *testing.T) {
	if os.Getenv("NEXUS_SANDBOX") != "1" {
		t.Skip()
	}
	port, err := strconv.ParseUint(os.Getenv("NEXUS_MOCK_PORT"), 10, 16)
	if err != nil || port == 0 {
		t.Fatal("模拟上游端口无效")
	}
	upstream = &http.Client{Transport: profileTransport{uint16(port)}, CheckRedirect: noRedirect}
	t.Setenv("NEXUS_PROVIDER", "openai")
	t.Setenv("NEXUS_LIVE", "1")
	t.Setenv("OPENAI_API_KEY", "offline")
	t.Setenv("NEXUS_OPENAI_KEY_FILE", "")
	dir = t.TempDir()
	if os.Getenv("NEXUS_RESIDENT") == "1" {
		// 只读导出本轮模拟计量，验收不再需要停掉网关。
		fmt.Println("JOURNAL", dir)
	}
	s := &Snapshot{Version: 1}
	for i, role := range []string{"chat", "agent", "workflow", "knowledge_text", "analytics", "eval", "legacy"} {
		key, project := "test-"+role, 21+i
		s.Keys = append(s.Keys, Key{ID: key, Project: project, Expires: sandboxExpiry(), Digest: fmt.Sprintf("%x", sha256.Sum256([]byte(key)))})
		s.Routes = append(s.Routes, Route{Project: project, Revision: project + 100, Provider: "openai", Model: "gpt-4.1"})
		s.Rules = append(s.Rules, Rules{Project: project, Generation: 1, Strict: true, Parallel: 2})
	}
	if !s.buildIndexes() {
		t.Fatal("应用项目绑定错误")
	}
	current.Store(s)
	serveSandbox()
	exportReceipts(t, s)
}
