package main

import (
	"context"
	"net/http/httptest"
	"testing"
	"time"
)

func TestAdaptive(t *testing.T) {
	r := Route{Provider: "openai", Project: 31, Revision: 18, Baseline: 17, Stable: "gpt-4.1-mini", Model: "gpt-4.1", Price: Rate{2000, 500, 8000}, BasePrice: Rate{400, 100, 1600}}
	simple := Chat{Messages: []Message{{"user", "什么是语义缓存？"}}, Max: 32}
	hard := Chat{Messages: []Message{{"user", "分析代码并证明结论"}}, Max: 32}
	if v, why := choose(r, simple); v.Model != r.Stable || why != "economy" || v.Price != r.BasePrice {
		t.Fatal(v, why)
	}
	if v, why := choose(r, hard); v.Model != r.Model || why != "complex" {
		t.Fatal(v, why)
	}
	if v, why := choose(r.stableRoute(), hard); v.Model != r.Stable || why != "fixed" {
		t.Fatal("越过灰度分组")
	}
	for range 3 {
		observe(r, false, 2500)
		observe(r.stableRoute(), false, 400)
	}
	if v, why := choose(r, hard); v.Model != r.Stable || why != "latency" {
		t.Fatal(v, why)
	}
	hard.Stream = true
	if _, why := choose(r, hard); why != "complex" {
		t.Fatal("普通请求耗时干扰流式路由")
	}
	history.Lock()
	delete(history.data, modelKey(r, false))
	delete(history.data, modelKey(r.stableRoute(), false))
	history.Unlock()
	k := Key{Project: 31, ID: "test"}
	id := fingerprint(k, r, simple)
	if id == fingerprint(k, r.stableRoute(), simple) {
		t.Fatal("版本串用")
	}
	for _, txt := range []string{"什么不是语义缓存？", "语义缓存 2.0 是什么", "什么是限流", "语义缓存如何配置"} {
		if intent(txt) == intent(simple.Messages[0].Content) {
			t.Fatal(txt)
		}
	}
	if intent("请问什么是AI？") != intent("人工智能是啥") {
		t.Fatal("同义主题")
	}
	input, out, cached := 20, 2, 10
	remember(id, r, Event{Input: &input, Output: &out, Cached: &cached}, []byte(`{"choices":[{"message":{"role":"assistant","content":"OK"},"finish_reason":"stop"}]}`))
	a, ok := lookup(id)
	if !ok || !a.Priced || a.Nano != 41000 || a.Tokens != 22 {
		t.Fatal(a)
	}
	a.Until = time.Now().Add(-time.Second)
	answers.Lock()
	answers.data[id] = a
	answers.Unlock()
	if _, ok := lookup(id); ok {
		t.Fatal("过期仍命中")
	}
}

func TestWorkerSafety(t *testing.T) {
	fixture(t, "mock", "mock-chat")
	j := batch{Owner: ticketOwner{"test", 1, 1, "mock"}, Input: batchInput{Prompts: []string{"private"}, Max: 32}, Items: []itemResult{{State: running, Attempts: 1}}}
	s := current.Load()
	s.Until = 0
	first := execute(j, 0)
	if first.State != queued || first.Next <= time.Now().Unix() {
		t.Fatal(first)
	}
	j.Items[0].Attempts = 3
	if execute(j, 0).State != jobFailed {
		t.Fatal("突破重试上限")
	}
	s.Until = time.Now().Unix() + 10
	ctx := context.WithValue(context.Background(), ownerContext{}, j.Owner)
	req := httptest.NewRequestWithContext(ctx, "POST", "/", nil)
	s.Routes[0].Revision++
	if _, _, ok := authorize(req, s); ok {
		t.Fatal("排队期间路由被替换")
	}
	s.Routes[0].Revision--
	s.Keys = nil
	s.buildIndexes()
	if _, _, ok := authorize(req, s); ok {
		t.Fatal("队列密钥已撤销")
	}
}

func TestHotAnswerPressure(t *testing.T) {
	answers.Lock()
	old := answers.data
	answers.data = map[cacheKey]answer{}
	answers.Unlock()
	defer func() { answers.Lock(); answers.data = old; answers.Unlock() }()
	a := answer{Choices: []byte("[{}]"), Until: time.Now().Add(time.Minute)}
	for i := 0; i < 256; i++ {
		warmLocal(cacheKey{byte(i)}, a)
	}
	lookup(cacheKey{})
	warmLocal(cacheKey{1, 1}, a)
	if _, ok := lookup(cacheKey{}); !ok {
		t.Fatal("热点被淘汰")
	}
	answers.Lock()
	stale := a
	stale.Until = time.Now().Add(-time.Second)
	answers.data[cacheKey{1, 1}] = stale
	answers.Unlock()
	warmLocal(cacheKey{2, 1}, a)
	answers.Lock()
	defer answers.Unlock()
	if _, ok := answers.data[cacheKey{1, 1}]; ok || len(answers.data) != 256 {
		t.Fatal("没有优先清理过期项")
	}
	if (answer{heat: 31, touched: time.Now().Add(-3 * time.Minute)}).popularity(time.Now()) != 0 {
		t.Fatal("热度未衰减")
	}
}

func TestLatencyNoise(t *testing.T) {
	if distinctLatency(0, 500) || distinctLatency(200, 249) || distinctLatency(1100, 1000) || !distinctLatency(1150, 1000) || !distinctLatency(120, 200) {
		t.Fatal("延迟偏好边界异常")
	}
}

func TestStreamFirstTokenWindow(t *testing.T) {
	r := Route{Project: 9433, Revision: 991, Provider: "mock"}
	first := int64(810)
	for range 3 {
		observeSuccess(r, true, nil, 700, 9000)
	}
	if latency(r, true) != 0 {
		t.Fatal("首字缺测不能混入完整耗时")
	}
	for range 3 {
		observeSuccess(r, true, &first, 700, 9000)
		observeSuccess(r, false, &first, 700, 9000)
	}
	if latency(r, true) != 110 || latency(r, false) != 9000 {
		t.Fatal("分流耗时错误")
	}
}
