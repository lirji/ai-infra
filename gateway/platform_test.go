package main

import "testing"

// 验证评测差值、灰度边界和缓存隔离，无需调用外部供应商。
func TestRoutingBoundary(t *testing.T) {
	v := strategy{Version: 1, Gap: 2, Scores: map[string]float64{"Java": 2, "分布式": 15}}
	candidate := Route{Provider: "openai", Model: "gpt-4.1", Stable: "gpt-4.1-mini", Revision: 3, Baseline: 2}
	candidate.Price.Input = 2000
	candidate.BasePrice.Input = 400
	c := Chat{Messages: []Message{{Role: "user", Content: "Java int 1+1"}}}
	got, d := plan(v, candidate, c, true)
	if got.Model != candidate.Stable || d.Reason != "economy" {
		t.Fatal(d)
	}
	v.Shadow = true
	if r, d := plan(v, candidate, c, true); r.Model != candidate.Model || d.Reason != "shadow_economy" {
		t.Fatal(d)
	}
	v.Shadow = false
	c.Messages[0].Content = "分布式副本"
	if r, d := plan(v, candidate.stableRoute(), c, true); r.Model != candidate.Stable || d.Proposed != candidate.Model || d.Reason != "shadow_quality" {
		t.Fatal(d)
	}
	if r, d := plan(v, candidate, c, true); r.Model != candidate.Model || d.Reason != "quality" {
		t.Fatal(d)
	}
	if _, d := plan(v, candidate, c, false); d.Reason != "fixed" {
		t.Fatal(d)
	}
	k := cacheKey{}
	before := keyVersion(v, d, k)
	v.Version++
	if keyVersion(v, d, k) == before {
		t.Fatal("策略变更应隔离缓存")
	}
	v.Percent = 100
	v.Prompt = 2
	v.Body = "新版本"
	v.Base = 1
	v.Previous = "旧版本"
	if id, body := v.template("a"); id != 2 || body != v.Body {
		t.Fatal("全量")
	}
	v.Percent = 0
	if id, body := v.template("a"); id != 1 || body != v.Previous {
		t.Fatal("回退")
	}
}

func TestEvidenceRequired(t *testing.T) {
	c := Chat{Messages: []Message{{Role: "user", Content: "Java int"}}}
	r := Route{Provider: "openai", Model: "gpt-4.1", Stable: "gpt-4.1-mini", Revision: 9, Baseline: 8}
	v := strategy{Version: 4}
	if out, d := plan(v, r, c, true); out.Model != r.Model || d.Reason != "no_evidence" {
		t.Fatal(d)
	}
	v.Scores = map[string]float64{"Java": 0}
	r.Stable = "unknown"
	if out, d := plan(v, r, c, true); out.Model != r.Model || d.Reason != "unsupported_pair" {
		t.Fatal(d)
	}
}

func TestProbabilityRoute(t *testing.T) {
	r := Route{Provider: "openai", Model: "gpt-4.1", Stable: "gpt-4.1-mini", Revision: 2, Baseline: 1}
	r.Price.Input = 2000
	r.BasePrice.Input = 400
	v := strategy{Version: 2, Gap: 2, Scores: map[string]float64{"数学逻辑": 0.5}}
	c := Chat{Messages: []Message{{Role: "user", Content: "事件 A 与 B 的条件概率是多少？"}}}
	if got, d := plan(v, r, c, true); got.Model != r.Model || d.Reason != "complex" {
		t.Fatal(d)
	}
	if got, _ := plan(v, r.stableRoute(), c, true); got.Model != r.Stable {
		t.Fatal("越过灰度边界")
	}
}

func TestGuardedRouting(t *testing.T) {
	r := Route{Provider: "openai", Model: "gpt-4.1-mini", Stable: "gpt-4.1", Revision: 3, Baseline: 2, Price: Rate{400, 100, 1600}, BasePrice: Rate{2000, 500, 8000}}
	v := strategy{Version: 2, Gap: 2, Scores: map[string]float64{"SQL": 0, "数学逻辑": 0, "日常问答": 0}}
	for _, q := range []string{"WHERE x NOT IN (2,NULL)", "哪个数能被九整除", "周一净变化是多少"} {
		c := Chat{Messages: []Message{{"user", q}}}
		if got, d := plan(v, r, c, true); got.Model != r.Stable || d.Reason != "complex" {
			t.Fatal(q, d)
		}
	}
	key := "openai/gpt-4.1-mini"
	cloud.Lock()
	old := cloud.states[key]
	cloud.states[key] = &breaker{active: 2, window: 2}
	cloud.Unlock()
	defer func() { cloud.Lock(); defer cloud.Unlock(); cloud.states[key] = old }()
	c := Chat{Messages: []Message{{"user", "你好"}}}
	if got, d := plan(v, r, c, true); got.Model != r.Stable || d.Reason != "pressure" {
		t.Fatal(d)
	}
	v.Shadow = true
	if got, _ := plan(v, r, c, true); got.Model != r.Model {
		t.Fatal("观察模式改写路由")
	}
}

// 双向灰度中的稳定版与候选版都按模型角色判断，成本和流式样本不能相互干扰。
func TestEconomyBaselineLatency(t *testing.T) {
	r := Route{Project: 672, Provider: "openai", Model: "gpt-4.1", Stable: "gpt-4.1-mini", Revision: 17, Baseline: 16, Price: Rate{2000, 500, 8000}, BasePrice: Rate{400, 100, 1600}}
	v := strategy{Version: 1, Gap: 2, Scores: map[string]float64{"日常问答": 0}}
	c := Chat{Messages: []Message{{"user", "你好"}}}
	defer func() {
		history.Lock()
		defer history.Unlock()
		delete(history.data, modelKey(r, false))
		delete(history.data, modelKey(r.stableRoute(), false))
	}()
	for range 3 {
		observe(r, false, 300)
		observe(r.stableRoute(), false, 2400)
	}
	if out, d := plan(v, r, c, true); out.Model != r.Model || d.Reason != "latency" {
		t.Fatal(d)
	}
	r.Preference = "COST"
	if out, _ := plan(v, r, c, true); out.Model != r.Stable {
		t.Fatal("成本偏好失效")
	}
	r.Preference = "LATENCY"
	r.Disabled = true
	if out, _ := plan(v, r, c, true); out.Model != r.Stable {
		t.Fatal("改派至禁用模型")
	}
	r.Disabled = false
	c.Stream = true
	if out, _ := plan(v, r, c, true); out.Model != r.Stable {
		t.Fatal("非流式样本污染路由")
	}
}

func TestCrossedPrices(t *testing.T) {
	c := Chat{Messages: []Message{{"user", "你好"}}, Max: 1}
	lowInput, lowOutput := Rate{100, 10, 1000}, Rate{500, 20, 200}
	if cheaperAtLimit(lowOutput, lowInput, c) {
		t.Fatal("短回答应优先低输入单价")
	}
	c.Max = 500
	if !cheaperAtLimit(lowOutput, lowInput, c) || cheaperAtLimit(Rate{}, lowInput, c) {
		t.Fatal("长回答或缺价错误")
	}
	v := strategy{Version: 1}
	key := keyVersion(v, decision{}, cacheKey{})
	v.Feedback = map[string]float64{"purpose": .99}
	if key == keyVersion(v, decision{}, cacheKey{}) {
		t.Fatal("反馈变更仍复用旧候选")
	}
}

func TestBusinessRiskEscalation(t *testing.T) {
	r := Route{Provider: "openai", Model: "gpt-4.1-mini", Stable: "gpt-4.1", Revision: 3, Baseline: 2, Price: Rate{400, 100, 1600}, BasePrice: Rate{2000, 500, 8000}}
	v := strategy{Version: 2, Gap: 2, Scores: map[string]float64{"业务场景": 0, "日常问答": 0}}
	for _, question := range []string{"取消订单", "核对账单", "发起退款", "查物流"} {
		c := Chat{Messages: []Message{{"user", question}}}
		if question == "查物流" {
			c.Tools = []toolSpec{{}}
		}
		if out, d := plan(v, r, c, true); out.Model != r.Stable || d.Reason != "complex" {
			t.Fatal(d)
		}
		if out, _ := plan(v, r, c, false); out.Model != r.Model {
			t.Fatal("覆盖固定路由")
		}
		shadow := v
		shadow.Shadow = true
		if out, d := plan(shadow, r, c, true); out.Model != r.Model || d.Proposed != r.Stable {
			t.Fatal(d)
		}
	}
}
