package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"
)

// 仅编入测试二进制。模拟工作区与业务网关不共享凭据、委托接口、事件目录或外部模型。
func TestIsolatedSandbox(t *testing.T) {
	if os.Getenv("NEXUS_SANDBOX") != "1" {
		t.Skip()
	}
	fixture(t, "mock", "mock-chat")
	snap := current.Load()
	for i, model := range []string{"embedding-default", "rerank-default", "vision-default", "asr-default", "tts-default"} {
		project := i + 2
		key := "test-" + model
		snap.Routes = append(snap.Routes, Route{Project: project, Revision: 1, Provider: "mock", Model: "mock-" + model})
		snap.Keys = append(snap.Keys, Key{ID: key, Digest: fmt.Sprintf("%x", sha256.Sum256([]byte(key))), Project: project, Expires: time.Now().Add(time.Hour)})
	}
	if !snap.buildIndexes() {
		t.Fatal("invalid sandbox bindings")
	}
	mockURL = "http://127.0.0.1:" + os.Getenv("NEXUS_MOCK_PORT") + "/v1/chat/completions"
	serveSandbox()
}

// 两类沙箱只共用回环控制面和请求入口。
func serveSandbox() {
	current.Load().Until = time.Now().Add(10 * time.Minute).Unix()
	// 在进程内验证重复请求。持久回执仍由隔离 PostgreSQL 测试覆盖。
	var mu sync.Mutex
	tickets := map[string]struct{ Request, Fingerprint string }{}
	fake := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.HasSuffix(r.URL.Path, "gateway-ticket") {
			var t struct{ Digest, Request, Fingerprint string }
			if json.NewDecoder(r.Body).Decode(&t) != nil {
				w.WriteHeader(400)
				return
			}
			mu.Lock()
			defer mu.Unlock()
			old, exists := tickets[t.Digest]
			state := "OK"
			if exists {
				state = "DUPLICATE"
				if old.Fingerprint != t.Fingerprint {
					state = "MISMATCH"
				}
			} else {
				tickets[t.Digest] = struct{ Request, Fingerprint string }{t.Request, t.Fingerprint}
			}
			writeJSON(w, 200, map[string]string{"state": state, "original": old.Request})
			return
		}
		w.WriteHeader(200)
	}))
	defer fake.Close()
	control = fake.URL + "/"
	mux := http.NewServeMux()
	taskRoutes(mux)
	mux.HandleFunc("GET /v1/models", infer)
	mux.HandleFunc("POST /v1/chat/completions", infer)
	server := httptest.NewServer(mux)
	defer server.Close()
	fmt.Println("SANDBOX", server.URL)
	// 无终端的隔离栈在收到结束标记后导出回执。临时容器拥有独立的 /tmp。
	if os.Getenv("NEXUS_STACK") == "1" {
		for i := 0; i < 2400; i++ {
			if _, err := os.Stat("/tmp/stack-finished"); err == nil {
				return
			}
			time.Sleep(200 * time.Millisecond)
		}
		panic("隔离应用未完成")
	}
	var line string
	fmt.Scanln(&line)
}
