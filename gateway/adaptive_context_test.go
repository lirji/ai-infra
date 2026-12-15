package main

import "testing"

func TestFormatIsNotCode(t *testing.T) {
	for q, want := range map[string]bool{"提取字段，只给 JSON 对象，不用代码块。": false, "写代码，不要代码块": true, "分析代码复杂度": true} {
		if needsReasoning(Chat{Messages: []Message{{"user", q}}}) != want {
			t.Fatal(q)
		}
	}
}
func TestWorkAndMemory(t *testing.T) {
	if queuePressure(0, 8, 90) != 0 || queuePressure(2, 12, 0) != 12 || queuePressure(1, 1, 20) != 5 {
		t.Fatal("队列压力")
	}
	a := memo{Facts: map[string]string{}}
	if !a.learn("记住：城市=杭州") || a.learn("城市是北京") || a.learn("记住：城市=杭州") {
		t.Fatal(a)
	}
	a.Summary = "杭州"
	if !a.learn("我的城市是南京。") || a.Facts["城市"] != "南京" || a.Summary != "" {
		t.Fatal(a)
	}
	if a.learn("我的城市是哪里？") || a.learn("我的城市是什么") {
		t.Fatal(a)
	}
	if amount([]Message{{"user", "hello"}}) != 10 {
		t.Fatal("o200k_base")
	}
}
