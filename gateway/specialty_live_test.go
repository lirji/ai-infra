package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"
)

// 仅用于隔离验收。故障发生在供应商传输层，故障请求不离开本机。
type specialtyUnavailable struct{}

func (specialtyUnavailable) RoundTrip(req *http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: 503, Header: make(http.Header), Body: io.NopCloser(strings.NewReader("{}")), Request: req}, nil
}

// 每个测试进程只消费一个合成请求，外部编排按原请求号核对独立控制面账本。
func TestSpecialtyLive(t *testing.T) {
	base := os.Getenv("SPECIALTY_LOOPBACK")
	if base == "" {
		t.Skip("仅限 tests/gpt_specialties.py")
	}
	if !regexp.MustCompile(`^http://127\.0\.0\.1:[0-9]+$`).MatchString(base) || !openAIWorkspace() || openAIKey() == "" {
		t.Fatal("隔离配置")
	}
	var trial struct {
		Model, Key, Intent string
		Body               json.RawMessage
		Fault              bool
	}
	if json.NewDecoder(io.LimitReader(os.Stdin, 8192)).Decode(&trial) != nil {
		t.Fatal("试验输入")
	}
	dir = t.TempDir()
	control = base + "/internal/v1/"
	refresh()
	s := current.Load()
	if s == nil || loadStrategies(s) != nil || !s.strategies[1].Shadow {
		t.Fatal("试验快照")
	}
	auth := "Bearer " + trial.Key
	k, r, ok := resolve(s, auth)
	if !ok || k.Project != 1 || r.Provider != "openai" || r.Model != trial.Model || (r.Model != "gpt-4.1-mini" && r.Model != "gpt-4.1") {
		t.Fatal("路由未命中")
	}
	if trial.Fault {
		upstream.Transport = specialtyUnavailable{}
	}
	server := httptest.NewServer(http.HandlerFunc(infer))
	defer server.Close()
	req, err := http.NewRequest("POST", server.URL+"/v1/chat/completions", bytes.NewReader(trial.Body))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", auth)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Idempotency-Key", trial.Intent)
	start := time.Now()
	res, err := server.Client().Do(req)
	if err != nil {
		t.Fatal("没有响应")
	}
	defer res.Body.Close()
	data, err := io.ReadAll(res.Body)
	if err != nil {
		t.Fatal("响应中断")
	}
	elapsed := time.Since(start).Milliseconds()
	replay()
	out := map[string]any{"status": res.StatusCode, "request": res.Header.Get("X-Request-Id"), "revision": res.Header.Get("X-Route-Revision"), "ms": elapsed}
	if res.StatusCode == 200 {
		var reply struct {
			Choices []struct{ Message struct{ Content string } }
		}
		if json.Unmarshal(data, &reply) != nil || len(reply.Choices) != 1 {
			t.Fatal("缺少回答")
		}
		out["answer"] = reply.Choices[0].Message.Content
	}
	b, _ := json.Marshal(out)
	fmt.Println("RESULT", string(b))
}
