package main

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"
)

// 仅编入测试二进制。模拟工作区与业务网关不共享凭据、委托接口、事件目录或外部模型。
func TestIsolatedSandbox(t *testing.T) {
	if os.Getenv("NEXUS_SANDBOX") != "1" {
		t.Skip()
	}
	fixture(t, "mock", "mock-chat")
	current.Load().Until = time.Now().Add(10 * time.Minute).Unix()
	fake := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(200) }))
	defer fake.Close()
	control = fake.URL + "/"
	mockURL = "http://127.0.0.1:" + os.Getenv("NEXUS_MOCK_PORT") + "/v1/chat/completions"
	mux := http.NewServeMux()
	mux.HandleFunc("POST /v1/chat/completions", infer)
	server := httptest.NewServer(mux)
	defer server.Close()
	fmt.Println("SANDBOX", server.URL)
	var line string
	fmt.Scanln(&line)
}
