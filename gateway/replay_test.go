package main

import (
	"encoding/json"
	"math"
	"os"
	"testing"
)

// 离线复用成对结果。题目仅参与分类，禁止打印题目、答案或发送外部请求。
func TestOfflineReplay(t *testing.T) {
	file := os.Getenv("NEXUS_REPLAY_FILE")
	if file == "" {
		t.Skip("需提供本地成对评测快照")
	}
	type result struct {
		OK    bool
		USD   *float64
		Model string
	}
	var input struct {
		Scores     map[string]float64
		Gap, Total int
		Rows       []struct {
			Question   string
			Full, Mini result
		}
	}
	data, err := os.ReadFile(file)
	if err != nil || json.Unmarshal(data, &input) != nil || input.Total <= 0 || len(input.Rows) != input.Total || len(input.Scores) == 0 {
		t.Fatal("评测不完整")
	}
	// 固定模拟强模型为基线，评估候选桶内的收益，不将其作为线上灰度成绩。
	v := strategy{Version: 1, Gap: input.Gap, Scores: input.Scores}
	r := Route{Provider: "openai", Revision: 2, Baseline: 1, Model: "gpt-4.1-mini", Stable: "gpt-4.1", Price: Rate{400, 100, 1600}, BasePrice: Rate{2000, 500, 8000}}
	var full, chosen float64
	var hits, small, baseline int
	for _, row := range input.Rows {
		if row.Question == "" || row.Full.Model != r.Stable || row.Mini.Model != r.Model || row.Full.USD == nil || row.Mini.USD == nil || *row.Full.USD < 0 || *row.Mini.USD < 0 {
			t.Fatal("缺失或不匹配的结果")
		}
		got, d := plan(v, r, Chat{Messages: []Message{{"user", row.Question}}}, true)
		pick := row.Full
		if d.Reason == "no_evidence" {
			t.Fatal("题型缺少证据")
		}
		if got.Model == r.Model {
			pick = row.Mini
			small++
		}
		full += *row.Full.USD
		chosen += *pick.USD
		if pick.OK {
			hits++
		}
		if row.Full.OK {
			baseline++
		}
	}
	t.Logf("samples=%d full_hits=%d replay_hits=%d mini_calls=%d full_usd=%.9f replay_usd=%.9f", input.Total, baseline, hits, small, full, chosen)
	if hits < baseline || float64(hits) < math.Ceil(.9*float64(input.Total)) || chosen >= full {
		t.Fatal("回放未达到基线或没有降本")
	}
}
