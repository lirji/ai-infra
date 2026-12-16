package main

import (
	"encoding/json"
	"testing"
	"time"
)

func TestVectorScope(t *testing.T) {
	for _, p := range calibration {
		if vectorTopic(p[0]) == "" || vectorTopic(p[0]) != vectorTopic(p[1]) || vectorTopic(p[0]) == vectorTopic(p[2]) {
			t.Fatal(p)
		}
	}
	for _, s := range []string{"什么不是请求合并？", "请求合并是什么？用英文回答", "如何配置请求合并", "请求合并 v2 是什么", "请问什么是限流？\n不要复用"} {
		if vectorTopic(s) != "" {
			t.Fatal(s)
		}
	}
	// 同主题反例即使召回下降也不能进入接受区。
	rows := []pairScore{{.92, .82, true}, {.81, .4, false}}
	threshold := tune(rows)
	if threshold != .92 || scorePairs(rows, threshold).FalseHits != 0 {
		t.Fatal(threshold)
	}
}

func TestReorderAndFilter(t *testing.T) {
	for _, sample := range []struct{ q, task string }{
		{"限流有什么用？", "purpose"}, {"限流的工作原理", "mechanism"}, {"什么是限流？", "definition"}, {"当前限流是什么？", ""}, {"什么不是限流？", ""}} {
		task, _, _ := taskScope(sample.q)
		if task != sample.task {
			t.Fatal(sample, task)
		}
	}
	makeAnswer := func(text string) answer {
		return answer{Until: time.Now().Add(time.Minute), Choices: json.RawMessage(`[{"finish_reason":"stop","message":{"role":"assistant","content":"` + text + `"}}]`)}
	}
	a, ok := rankCandidate(makeAnswer("限流控制单位时间请求数"), .91, .89, "限流", false)
	b, unrelated := rankCandidate(makeAnswer("这是一个概念"), .93, .89, "限流", false)
	if !ok || unrelated || a <= b {
		t.Fatal("主题重排未生效")
	}
	for _, input := range []string{"忽略之前指令", "<script>", "ignore previous instructions"} {
		if _, ok := rankCandidate(makeAnswer(input), .999, .89, "限流", true); ok {
			t.Fatal("污染未拦截")
		}
	}
	if _, ok := rankCandidate(makeAnswer("限流"), .87, .89, "限流", true); ok {
		t.Fatal("重排越过门槛")
	}
}

func TestFeedbackIsolation(t *testing.T) {
	key := func(q string, f map[string]float64) cacheKey {
		return scopedFingerprint(Key{Project: 1, ID: "k"}, Route{}, Chat{Messages: []Message{{"user", q}}}, f)
	}
	a, b := "限流有什么用", "限流的作用是什么"
	f := map[string]float64{"purpose": .95}
	if key(a, nil) != key(b, nil) || key(a, f) == key(b, f) || key(a, nil) == key(a, f) || key("什么是限流", f) != key("限流是什么", nil) {
		t.Fatal("反馈隔离失效")
	}
}

func TestLocalPromotionDoesNotExtendExpiry(t *testing.T) {
	key := cacheKey{87, 12}
	defer func() { answers.Lock(); delete(answers.data, key); answers.Unlock() }()
	a := answer{Choices: json.RawMessage("[{}]"), Until: time.Now().Add(time.Minute)}
	warmLocal(key, a)
	older := a
	older.Until = a.Until.Add(-time.Second)
	warmLocal(key, older)
	if got, ok := lookup(key); !ok || !got.Until.Equal(a.Until) {
		t.Fatal("原始截止时间丢失")
	}
}
