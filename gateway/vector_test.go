package main

import "testing"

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
