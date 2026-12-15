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
