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
	if os.Getenv("NEXUS_RESIDENT") == "1" {
		// 常驻栈运行本地 CPU 模型，沿用已配置供应商的响应头时限。
		transport := upstream.Transport.(*http.Transport).Clone()
		transport.ResponseHeaderTimeout = 20 * time.Second
		upstream = &http.Client{Transport: transport, CheckRedirect: noRedirect}
	}
	snap := current.Load()
	for i, model := range []string{"embedding-default", "rerank-default", "vision-default", "asr-default", "tts-default"} {
		project := i + 2
		key := "test-" + model
		snap.Routes = append(snap.Routes, Route{Project: project, Revision: 1, Provider: "mock", Model: "mock-" + model})
		snap.Keys = append(snap.Keys, Key{ID: key, Digest: fmt.Sprintf("%x", sha256.Sum256([]byte(key))), Project: project, Expires: sandboxExpiry()})
	}
	// 第二个合成租户使用独立项目和密钥，验证已认证的跨租户文档访问。
	if os.Getenv("NEXUS_RESIDENT") == "1" && os.Getenv("NEXUS_STACK") == "1" {
		key := "test-tenant-b-embedding"
		snap.Routes = append(snap.Routes, Route{Project: 12, Revision: 1, Provider: "mock", Model: "mock-embedding-default"})
		snap.Keys = append(snap.Keys, Key{ID: key, Digest: fmt.Sprintf("%x", sha256.Sum256([]byte(key))), Project: 12, Expires: sandboxExpiry()})
	}
	if !snap.buildIndexes() {
		t.Fatal("invalid sandbox bindings")
	}
	mockURL = "http://127.0.0.1:" + os.Getenv("NEXUS_MOCK_PORT") + "/v1/chat/completions"
	serveSandbox()
}

// 两类沙箱共用回环控制面和请求入口。
func sandboxExpiry() time.Time {
	// 常驻模式仅供断网测试容器，管理器在到期前轮换整个测试栈。
	if os.Getenv("NEXUS_RESIDENT") == "1" && os.Getenv("NEXUS_STACK") == "1" {
		return time.Now().Add(30 * 24 * time.Hour)
	}
	return time.Now().Add(10 * time.Minute)
}

func serveSandbox() {
	current.Load().Until = sandboxExpiry().Unix()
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
	mux.HandleFunc("GET /v1/capabilities", infer)
	mux.HandleFunc("POST /v1/chat/completions", infer)
	server := httptest.NewServer(mux)
	defer server.Close()
	fmt.Println("SANDBOX", server.URL)
	// 无终端的隔离栈在收到结束标记后导出回执。临时容器拥有独立的 /tmp。
	if os.Getenv("NEXUS_STACK") == "1" {
		for i := 0; i < 2400 || os.Getenv("NEXUS_RESIDENT") == "1"; i++ {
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
