package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

func fixture(t *testing.T, provider, model string) {
	dir = t.TempDir()
	paid.Store(0)
	s := &Snapshot{Version: 5, Until: time.Now().Unix() + 100, Routes: []Route{{Project: 1, Revision: 1, Provider: provider, Model: model}}, Keys: []Key{{ID: "test", Digest: fmt.Sprintf("%x", sha256.Sum256([]byte("test"))), Project: 1, Expires: time.Now().Add(time.Hour)}}}
	if !s.buildIndexes() {
		t.Fatal("测试快照无效")
	}
	current.Store(s)
}
func simulate(stream bool) *httptest.ResponseRecorder {
	r := httptest.NewRequest("POST", "/v1/chat/completions", strings.NewReader(fmt.Sprintf(`{"model":"nexus-chat","stream":%v,"max_tokens":32,"messages":[{"role":"user","content":"请只回复 OK"}]}`, stream)))
	r.Header.Set("Authorization", "Bearer test")
	w := httptest.NewRecorder()
	infer(w, r)
	return w
}
func TestExpiry(t *testing.T) {
	fixture(t, "mock", "mock-chat")
	current.Load().Until = 0
	if simulate(false).Code != 503 {
		t.Fatal("expired snapshot")
	}
}
func TestRecovery(t *testing.T) {
	fixture(t, "mock", "mock-chat")
	e := Event{ID: "one", Project: 1, Outcome: "UNKNOWN"}
	if save(e, ".started") != nil {
		t.Fatal("write")
	}
	e.ID = "two"
	e.Outcome = "SUCCEEDED"
	if finish(e) != nil || recoverEvents() != nil {
		t.Fatal("recover")
	}
	var mu sync.Mutex
	seen := map[string]string{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var x Event
		json.NewDecoder(r.Body).Decode(&x)
		mu.Lock()
		defer mu.Unlock()
		seen[x.ID] = x.Outcome
	}))
	defer srv.Close()
	old := control
	control = srv.URL + "/"
	defer func() { control = old }()
	replay()
	replay()
	if seen["one"] != "UNKNOWN" || seen["two"] != "SUCCEEDED" {
		t.Fatal(seen)
	}
	dir = filepath.Join(dir, "missing")
	if simulate(false).Code != 503 {
		t.Fatal("storage must fail closed")
	}
}
func TestProviders(t *testing.T) {
	for _, v := range []struct{ p, m, k, limit string }{{"openai", "gpt-4.1-mini", "OPENAI_API_KEY", "max_completion_tokens"}, {"openai", "gpt-4.1", "OPENAI_API_KEY", "max_completion_tokens"}, {"bailian", "qwen-plus", "DASHSCOPE_API_KEY", "max_tokens"}} {
		fixture(t, v.p, v.m)
		t.Setenv("NEXUS_PROVIDER", "")
		t.Setenv("NEXUS_SMOKE", "")
		if simulate(true).Code != 503 {
			t.Fatal("disabled")
		}
		t.Setenv("NEXUS_SMOKE", v.p)
		t.Setenv(v.k, "fixture")
		t.Setenv("BAILIAN_BASE_URL", "https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1")
		c := Chat{Max: 32, Stream: true, Messages: []Message{{"user", "请只回复 OK"}}}
		for i := 0; i < 3; i++ {
			req, err := request(context.Background(), current.Load().Routes[0], c)
			if i == 2 {
				if err == nil {
					t.Fatal("budget")
				}
				break
			}
			if err != nil {
				t.Fatal(err)
			}
			body, _ := io.ReadAll(req.Body)
			if !bytes.Contains(body, []byte(v.limit)) || req.URL.Scheme != "https" || req.Header.Get("Authorization") != "Bearer fixture" {
				t.Fatal(v.p)
			}
		}
	}
}

// 独立进程中的真实冒烟。只有显式选择渠道后才允许固定两条测试请求。
func TestLive(t *testing.T) {
	p := os.Getenv("NEXUS_SMOKE")
	model := map[string]string{"openai": "gpt-4.1-mini", "bailian": "qwen-plus"}[p]
	if model == "" {
		t.Skip("offline")
	}
	fixture(t, p, model)
	// 独立冒烟使用临时控制面，避免将两次固定短句写入实际工作区。
	if p == "openai" {
		current.Load().Rules = []Rules{{Project: 1, Generation: 1}}
		current.Load().buildIndexes()
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/reserve" {
				w.WriteHeader(404)
			}
		}))
		old := control
		control = srv.URL + "/"
		defer func() { control = old; srv.Close() }()
	}
	upstream.Transport.(*http.Transport).ResponseHeaderTimeout = 20 * time.Second
	modes := []bool{false, true}
	if os.Getenv("NEXUS_JSON_ONLY") == "1" {
		modes = []bool{false}
	} else if os.Getenv("NEXUS_STREAM_ONLY") == "1" {
		modes = []bool{true}
	}
	for _, stream := range modes {
		w := simulate(stream)
		if w.Code != 200 || !validProbe(w.Body.String(), stream) {
			t.Fatalf("provider=%s stream=%v status=%d", p, stream, w.Code)
		}
		// 与网关持久化的终态对照，缺失用量不能按零计。
		id := w.Header().Get("X-Request-Id")
		data, err := os.ReadFile(filepath.Join(dir, id+".ready"))
		var e Event
		if err != nil || json.Unmarshal(data, &e) != nil || e.ID != id || e.Outcome != "SUCCEEDED" || e.Input == nil || e.Output == nil || e.First == nil || *e.First > e.Duration {
			t.Fatal("请求终态、耗时或用量不完整")
		}
		t.Logf("provider=%s model=%s stream=%v status=%d request=%s first_content_ms=%d duration_ms=%d input_tokens=%d output_tokens=%d finish=stop", p, model, stream, w.Code, id, *e.First, e.Duration, *e.Input, *e.Output)
	}
}
