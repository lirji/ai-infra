package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"
	"unicode/utf8"
)

// 只编入测试二进制。校验真实 OpenAI 请求格式，在内存中从注入的文档提取答案。
// 没有底层网络传输，也没有从评测期望值复制答案的路径。
type replayTransport struct{}

var demoFacts = map[string]*regexp.Regexp{
	"退款": regexp.MustCompile("退款时限是([0-9]+天)"),
	"城市": regexp.MustCompile("从([^，。]+)发货"),
	"换货": regexp.MustCompile("换货需要提供([^。]+)"),
	"休息": regexp.MustCompile("客服每(周.)休息"),
	"快递": regexp.MustCompile("使用(.+)快递"),
}

// 只从当前文档块取值并引用该块，不能从相邻干扰文档中拼出答案。
var demoSource = regexp.MustCompile(`(?s)<source id="(nexus-(?:customer-source|refund|shipping|policy|hours|delivery)\.md#0)"[^>]*>(.*?)</source>`)

func extractDemo(source, question string) string {
	for _, block := range demoSource.FindAllStringSubmatch(source, -1) {
		id, doc := block[1], block[2]
		for term, pattern := range demoFacts {
			if strings.Contains(question, term) {
				if m := pattern.FindStringSubmatch(doc); m != nil {
					return m[1] + " [doc=" + id + "]"
				}
			}
		}
	}
	return ""
}

func (replayTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	defer req.Body.Close()
	var payload struct {
		Model    string
		Messages []Message
		Limit    int `json:"max_completion_tokens"`
	}
	if req.URL.String() != "https://api.openai.com/v1/chat/completions" || req.Header.Get("Authorization") != "Bearer offline" ||
		json.NewDecoder(req.Body).Decode(&payload) != nil || payload.Model != "gpt-4.1" || payload.Limit != 128 || len(payload.Messages) != 2 {
		return nil, fmt.Errorf("意外的回放请求")
	}
	source, question := payload.Messages[0].Content, payload.Messages[1].Content
	answer := extractDemo(source, question)
	if answer == "" {
		return nil, fmt.Errorf("合成知识来源未命中")
	}
	// 合成计量单位按字符计算，只用于校验事件与回执相等及费用计算，不代表 GPT 分词。
	input, output := utf8.RuneCountInString(source+question), utf8.RuneCountInString(answer)
	w := httptest.NewRecorder()
	writeJSON(w, 200, map[string]any{
		"id": "chatcmpl-offline", "object": "chat.completion", "model": payload.Model, "created": time.Now().Unix(),
		"choices": []any{map[string]any{"index": 0, "finish_reason": "stop", "message": Message{"assistant", answer}}},
		"usage":   map[string]int{"prompt_tokens": input, "completion_tokens": output, "total_tokens": input + output},
	})
	return w.Result(), nil
}

func TestDemoGrounding(t *testing.T) {
	multi := `<source id="nexus-refund.md#0">无</source><source id="private.md#0">退款时限是9天。</source>`
	if extractDemo(multi, "退款") != "" || extractDemo(multi+`<source id="nexus-shipping.md#0" type="file">从杭州发货。</source>`, "城市") != "杭州 [doc=nexus-shipping.md#0]" {
		t.Fatal("不得引用其他文档的内容")
	}
	doc := `<source id="nexus-customer-source.md#0">退款时限是9天。</source>`
	if extractDemo(doc, "退款") != "9天 [doc=nexus-customer-source.md#0]" || extractDemo("", "退款") != "" ||
		extractDemo(strings.Replace(doc, "#0", "#1", 1), "退款") != "" {
		t.Fatal("答案必须来自指定来源")
	}
}

// 独立进程启用 GPT 适配器。先封闭出口，再设置测试身份，绝不读取工作区的策略或密钥。
func TestBusinessReplay(t *testing.T) {
	if os.Getenv("NEXUS_SANDBOX") != "1" {
		t.Skip()
	}
	upstream = &http.Client{Transport: replayTransport{}, CheckRedirect: noRedirect}
	t.Setenv("NEXUS_PROVIDER", "openai")
	t.Setenv("NEXUS_LIVE", "1")
	t.Setenv("OPENAI_API_KEY", "offline")
	t.Setenv("NEXUS_OPENAI_KEY_FILE", "")
	dir = t.TempDir()
	s := &Snapshot{Version: 1}
	for i, group := range []string{"oracle", "candidate"} {
		key := "test-" + group
		project := 11 + i
		s.Keys = append(s.Keys, Key{ID: key, Project: project, Expires: time.Now().Add(10 * time.Minute), Digest: fmt.Sprintf("%x", sha256.Sum256([]byte(key)))})
		s.Routes = append(s.Routes, Route{Project: project, Revision: 2 + i, Provider: "openai", Model: "gpt-4.1"})
		s.Rules = append(s.Rules, Rules{Project: project, Generation: 1, Strict: true, Parallel: 2})
	}
	if !s.buildIndexes() {
		t.Fatal("无效回放配置")
	}
	current.Store(s)
	serveSandbox()
	exportReceipts(t, s)
}

func exportReceipts(t *testing.T, s *Snapshot) {
	// 服务已停止，读取网关自己的终态文件，与 Java 侧捕获的事件独立核对。
	files, err := os.ReadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	for _, file := range files {
		e, _, err := readReceipt(filepath.Join(dir, file.Name()))
		if err != nil || filepath.Ext(file.Name()) != ".ready" || e.Status != 200 {
			t.Fatal("缺少成功回执")
		}
		route := s.Routes[s.byRoute[e.Project]]
		row, _ := json.Marshal(map[string]any{"id": e.ID, "project": e.Project, "revision": e.Revision,
			"model": route.Model, "input_tokens": e.Input, "output_tokens": e.Output, "first_ms": e.First, "outcome": e.Outcome})
		fmt.Println("RECEIPT", string(row))
	}
}
