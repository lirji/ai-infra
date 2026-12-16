package main

import (
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestProfileBeforeDispatch(t *testing.T) {
	fixture(t, "openai", "gpt-4.1-mini")
	r := &current.Load().Routes[0]
	r.Disabled = true
	if simulate(false).Code != 403 {
		t.Fatal("已停用")
	}
	r.Disabled = false
	r.NoStream = true
	if simulate(true).Code != 400 {
		t.Fatal("禁止流式")
	}
	r.ContextLimit = 10
	if simulate(false).Code != 400 {
		t.Fatal("超出上下文")
	}
	r.BaseDisabled = true
	if r.stableRoute().permitsModel() {
		t.Fatal("基线绕过")
	}
}

// 仅由隔离实例启动。经真实 HTTP 入口、共享准入、OpenAI 真实生成、磁盘补报到独立账本。
func TestEvolutionFlow(t *testing.T) {
	base := os.Getenv("NEXUS_TEST_CONTROL")
	if base == "" {
		t.Skip("使用 scripts/verify-evolution --openai")
	}
	if !strings.HasPrefix(base, "http://127.0.0.1:") {
		t.Fatal("仅允许本地")
	}
	dir = t.TempDir()
	control = base + "/internal/v1/"
	refresh()
	s := current.Load()
	if s == nil || s.Version == 0 {
		t.Fatal("授权未就绪")
	}
	if err := loadStrategies(s); err != nil || !s.strategies[1].Shadow {
		t.Fatal("策略版本", err)
	}
	old := s.Version
	s.Version++
	if loadStrategies(s) == nil {
		t.Fatal("版本冲突未拒绝")
	}
	s.Version = old
	if !openAIWorkspace() || os.Getenv("OPENAI_API_KEY") == "" || !strings.HasPrefix(os.Getenv("NEXUS_TEST_CONTROL"), "http://127.0.0.1:") {
		t.Fatal("需要显式启用本机 OpenAI 验收")
	}
	k, route, ok := resolve(s, "Bearer "+os.Getenv("NEXUS_TEST_KEY"))
	if !ok || k.Project != 1 || route.Provider != "openai" || route.Model != "gpt-4.1-mini" || route.Baseline != 0 || route.GuardVersion < 1 {
		t.Fatal("拒绝非预期模型或策略")
	}
	gw := httptest.NewServer(http.HandlerFunc(infer))
	defer gw.Close()
	upstream.Transport.(*http.Transport).ResponseHeaderTimeout = 20 * time.Second
	modes := []bool{false, true}
	if os.Getenv("NEXUS_TEST_STREAM_ONLY") == "1" {
		modes = []bool{true}
	}
	for _, stream := range modes {
		body := fmt.Sprintf(`{"model":"nexus-chat","messages":[{"role":"user","content":"Reply only OK"}],"stream":%t,"max_tokens":16}`, stream)
		req, _ := http.NewRequest("POST", gw.URL+"/v1/chat/completions", strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+os.Getenv("NEXUS_TEST_KEY"))
		req.Header.Set("Idempotency-Key", fmt.Sprintf("openai-%t", stream))
		start := time.Now()
		resp, err := gw.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		b, err := io.ReadAll(resp.Body)
		resp.Body.Close()
		t.Logf("OpenAI stream=%v status=%d elapsed=%s request=%s", stream, resp.StatusCode, time.Since(start), resp.Header.Get("X-Request-Id"))
		replay()
		if err != nil || resp.StatusCode != 200 || !strings.Contains(string(b), "OK") || stream && !strings.Contains(string(b), "[DONE]") {
			t.Fatal("真实验证未通过，停止出站")
		}
	}
	files, _ := filepath.Glob(filepath.Join(dir, "*"))
	if len(files) != 0 {
		t.Fatal("用量未完成", len(files))
	}
}

// 不发起生成。用独立控制面的真实占位验证两个查询入口、凭证隔离和请求号一致性。
func TestReceiptFlow(t *testing.T) {
	base := os.Getenv("NEXUS_RECEIPT_CONTROL")
	if base == "" {
		t.Skip("使用 scripts/verify-evolution")
	}
	if !strings.HasPrefix(base, "http://127.0.0.1:") {
		t.Fatal("仅允许本地")
	}
	control = base + "/internal/v1/"
	refresh()
	if current.Load() == nil {
		t.Fatal("无快照")
	}
	previous := current.Load()
	auth, route := authReused.Load(), routesReused.Load()
	refresh()
	if current.Load() == previous || authReused.Load() != auth+1 || routesReused.Load() != route+1 {
		t.Fatal("增量续租失败")
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/requests/{id}", requestReceipt)
	test := func(path, key, idem string, status int) {
		req := httptest.NewRequest("GET", "/v1/requests/"+path, nil)
		req.Header.Set("Authorization", "Bearer "+os.Getenv(key))
		if idem != "" {
			req.Header.Set("Idempotency-Key", idem)
		}
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, req)
		if rec.Code != status || rec.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("查询状态错误", rec.Code)
		}
		if status == 200 && (!strings.Contains(rec.Body.String(), os.Getenv("NEXUS_RECEIPT_ID")) || !strings.Contains(rec.Body.String(), "UNCONFIRMED")) {
			t.Fatal("状态或编号不一致")
		}
	}
	test("by-key", "NEXUS_TEST_KEY", "status", 200)
	test(os.Getenv("NEXUS_RECEIPT_ID"), "NEXUS_TEST_KEY", "", 200)
	test("by-key", "NEXUS_SECOND_KEY", "status", 404)
	test("by-key", "NEXUS_TEST_KEY", "", 400)
	test("by-key", "NOT_SET", "status", 401)
}
