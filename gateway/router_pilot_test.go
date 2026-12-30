package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestShadowExclusions(t *testing.T) {
	path := filepath.Join(t.TempDir(), "shadow.json")
	t.Setenv("NEXUS_ROUTER_SHADOW_FILE", path)
	m := shadowModel{FeatureVersion: 1, Project: 7, Strong: "gpt-4.1", Economy: "gpt-4.1-mini", Threshold: .9, Weights: make([]float64, 3+len(featureCategories)), SourceDigest: strings.Repeat("a", 64), Evidence: newRequestID(), EvaluationRun: newRequestID(), Expires: time.Now().Unix() + 60}
	m.Weights[0] = 8
	raw, _ := json.Marshal(map[string]any{"status": "SHADOW_ONLY", "artifact": m})
	if err := os.WriteFile(path, raw, 0600); err != nil {
		t.Fatal(err)
	}
	policies := map[int]strategy{7: {Evidence: m.Evidence, Strong: m.Strong, Economy: m.Economy}}
	attachShadow(policies)
	pilot := policies[7].pilot
	price := Rate{Input: 2, Output: 4}
	r := Route{Project: 7, Provider: "openai", Model: m.Economy, Stable: m.Strong, Price: price, BasePrice: price, Revision: 2, Baseline: 1}
	c := Chat{Model: alias, Messages: []Message{{Role: "user", Content: "Java int"}}}
	if ok, small := pilot.suggest(r, c, "Java", true); !ok || !small {
		t.Fatal("未产生建议")
	}
	for i := 0; i < 9; i++ {
		q, route, category, auto := c, r, "Java", true
		switch i {
		case 0:
			q.Model = m.Strong
		case 1:
			category = "unknown"
		case 2:
			route.BasePrice = Rate{}
		case 3:
			q.Messages = []Message{{Role: "user", Content: "发起退款"}}
		case 4:
			route.AllowedModels = m.Strong
		case 5:
			q.Stream = true
		case 6:
			auto = false
		case 7:
			route.Project = 8
		case 8:
			pilot.Expires = 1
		}
		if ok, _ := pilot.suggest(route, q, category, auto); ok {
			t.Fatal(i)
		}
	}
}

func TestCoverageFirstReason(t *testing.T) {
	p := strategy{}
	c := Chat{Model: alias}
	for _, row := range []struct {
		auto, reserved bool
		want           exclusion
	}{
		{false, true, fixedShadow}, {true, true, reservedShadow}, {true, false, missingShadow},
	} {
		before := shadowCoverage[row.want].Load()
		observeShadow(p, Route{}, c, "Java", row.auto, row.reserved)
		if shadowCoverage[row.want].Load() != before+1 {
			t.Fatal(row)
		}
	}
	labels := map[string]bool{}
	for _, name := range exclusionNames {
		if name == "" || labels[name] {
			t.Fatal(name)
		}
		labels[name] = true
	}
}

// 使用训练端生成的同一组 UTF-8 内容，覆盖截断、归一化和阈值两侧。
func TestRouterParity(t *testing.T) {
	path := os.Getenv("NEXUS_PARITY_FILE")
	if path == "" {
		t.Skip("由 tests/router_parity.py 提供训练器向量")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Category, Content string
		Turns             int
		Weights           []float64
		Threshold         float64
		Economy           bool
	}
	if err := json.Unmarshal(raw, &cases); err != nil || len(cases) < 128 {
		t.Fatalf("训练向量不完整 %v", err)
	}
	price := Rate{Input: 2, Output: 4}
	r := Route{Project: 7, Provider: "openai", Model: "gpt-4.1-mini", Stable: "gpt-4.1", Price: price, BasePrice: price, Revision: 2, Baseline: 1}
	for i, v := range cases {
		m := shadowModel{FeatureVersion: 1, Project: r.Project, Strong: r.Stable, Economy: r.Model, Threshold: v.Threshold, Weights: v.Weights, Expires: time.Now().Unix() + 60}
		c := Chat{Model: alias, Messages: make([]Message, v.Turns)}
		c.Messages[0] = Message{Role: "user", Content: v.Content}
		if reason, small := m.scoreFeatures(len(v.Content), v.Turns, v.Category); reason != eligibleShadow || small != v.Economy {
			t.Fatalf("向量 %d 类别 %s 字节 %d 轮次 %d 排除 %s 建议 %t", i, v.Category, len(v.Content), v.Turns, exclusionNames[reason], small)
		}
		if v.Turns > 1 {
			if reason, small := m.classify(r, c, v.Category); reason != riskShadow || small {
				t.Fatal("多轮不可越过风险检查")
			}
			continue
		}
		if reason, small := m.classify(r, c, v.Category); reason != eligibleShadow || small != v.Economy {
			t.Fatal("单轮建议不一致")
		}
		if reason, _ := m.classify(r, c, "unknown"); reason != categoryShadow {
			t.Fatal("未知类别应回退")
		}
	}
}

func TestShadowReceiptScope(t *testing.T) {
	t.Setenv("NEXUS_DECISION_RECEIPTS", "1")
	t.Setenv("NEXUS_ROUTER_OBSERVATIONS", "")
	p := strategy{Strong: "s", Economy: "e"}
	c := Chat{Messages: []Message{{Role: "user", Content: "secret-question"}}}
	if observeShadow(p, Route{}, c, "Java", true, false) != "" {
		t.Fatal("未启用时不采集")
	}
	t.Setenv("NEXUS_ROUTER_OBSERVATIONS", "1")
	for _, tc := range []struct {
		auto, reserved bool
		reason         string
	}{{true, false, "missing"}, {true, true, "reserved"}, {false, true, "fixed"}} {
		raw := observeShadow(p, Route{}, c, "Java", tc.auto, tc.reserved)
		var row map[string]any
		if json.Unmarshal([]byte(raw), &row) != nil || row["first"] != tc.reason || row["suggestion"] != nil || strings.Contains(raw, "secret-question") {
			t.Fatal("首因、建议或隐私字段异常")
		}
	}
	p.pilot = &shadowModel{Strong: "s", Economy: "e", FeatureVersion: 1}
	var a, b map[string]any
	json.Unmarshal([]byte(shadowObservation(p, Route{}, eligibleShadow, true, true, false)), &a)
	json.Unmarshal([]byte(shadowObservation(p, Route{Price: Rate{Input: 2}}, eligibleShadow, false, true, false)), &b)
	if a["prices"] == b["prices"] || a["artifact"] != b["artifact"] || a["suggestion"] != "e" || b["suggestion"] != "s" {
		t.Fatal("价卡变化或双侧建议未绑定")
	}
}

// 逐条经过实际观察入口，同时触发多个排除条件时只能增加一个首因。
func TestCoverageConservation(t *testing.T) {
	price := Rate{Input: 2, Output: 4}
	for want := eligibleShadow; want < exclusionCount; want++ {
		m := shadowModel{FeatureVersion: 1, Project: 7, Strong: "gpt-4.1", Economy: "gpt-4.1-mini", Weights: make([]float64, 3+len(featureCategories)), Threshold: .9, Expires: time.Now().Unix() + 60}
		p := strategy{Scores: map[string]float64{"Java": 1}, pilot: &m}
		r := Route{Project: 7, Provider: "openai", Model: m.Economy, Stable: m.Strong, Price: price, BasePrice: price, Revision: 2, Baseline: 1}
		c := Chat{Model: alias, Messages: []Message{{Role: "user", Content: "Java int"}}, Max: 128}
		switch want {
		case missingShadow:
			p.pilot = nil
		case expiredShadow:
			m.Expires = 1
		case pairShadow:
			r.Project++
		case modeShadow:
			c.Stream = true
		case policyShadow:
			r.DenyCloud = true
		case unpricedShadow:
			r.BasePrice = Rate{}
		case contextShadow:
			r.ContextLimit = 1
		case riskShadow:
			c.Messages = nil
		case categoryShadow:
			p.Scores = nil
		}
		var before [exclusionCount]int64
		for i := range before {
			before[i] = shadowCoverage[i].Load()
		}
		observeShadow(p, r, c, "Java", want != fixedShadow, want == fixedShadow || want == reservedShadow)
		for i, n := range before {
			if exclusion(i) == want {
				n++
			}
			if shadowCoverage[i].Load() != n {
				t.Fatalf("预期首因 %s，计数异常 %s", exclusionNames[want], exclusionNames[i])
			}
		}
	}
}
