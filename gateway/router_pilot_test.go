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
