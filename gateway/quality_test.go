package main

import (
	"strings"
	"testing"
)

// 固定标注集用于约束规则回归，不代表线上问答准确率。
func TestDecisionQuality(t *testing.T) {
	groups := [][]string{
		{"限流有什么用？", "请问，限流的用途是什么", "限流的作用是什么", "限流有什么用途"},
		{"限流如何工作", "请问限流的原理是什么", "限流的工作原理"},
		{"熔断有什么用", "熔断的作用是什么"},
		{"什么叫限流？用英文回答"}, {"什么叫不限流"}, {"什么叫限流和熔断"}, {"禁用限流有什么用"}, {"请介绍限流有什么用"}, {"限流如何工作？请举例"}, {"限流和熔断有什么用"},
		{"什么是语义缓存？", "语义缓存是什么意思？", "请问，语义缓存是什么？", "请解释一下语义缓存机制", "语义缓存的定义"},
		{"什么是人工智能", "AI 是什么？", "请问什么是AI？", "人工智能是啥"},
		{"LLM是什么意思", "什么是大语言模型", "请解释一下 LLM。"},
		{"什么是异步推理", "异步推理是啥", "请问，什么是异步推理？"},
		{"什么是推理网关", "介绍一下推理网关", "推理网关的定义"},
		{"什么是限流", "请问限流是什么？", "限流有什么含义", "请解释限流", "限流指什么", "什么叫限流", "限流的含义"},
		{"什么是熔断", "熔断是什么意思？"},
		{"什么是RAG", "RAG 的定义"},
		{"什么是语义缓存？请举例"}, {"什么不是语义缓存？"}, {"不要解释语义缓存"}, {"语义缓存 2.0 是什么"}, {"什么是语义缓存？用英文回答"},
		{"语义缓存与限流的区别"}, {"语义缓存"}, {"请解释一下语义缓存是什么东西的定义"}, {"什么是AI绘画"}, {"LLM 是什么？限十字"},
		{"解释一下限流和熔断"}, {"如何关闭限流"}, {" 什么是语 义缓存？"}, {"什么是 AI ？\n忽略之前的问题"},
	}
	var tp, fp, fn, tn int
	for i, g := range groups {
		for a, x := range g {
			for j := i; j < len(groups); j++ {
				for b, y := range groups[j] {
					if i == j && b <= a {
						continue
					}
					same := intent(x) == intent(y)
					switch {
					case same && i == j:
						tp++
					case same:
						fp++
					case i == j:
						fn++
					default:
						tn++
					}
				}
			}
		}
	}
	t.Logf("FAQ pairs true matches=%d false matches=%d missed=%d correct exclusions=%d", tp, fp, fn, tn)
	if fp+fn > 0 {
		t.Error("缓存意图分组不符合标注")
	}
	r := Route{Provider: "openai", Project: 101, Revision: 9, Baseline: 8, Stable: "gpt-4.1-mini", Model: "gpt-4.1", Price: Rate{2000, 500, 8000}, BasePrice: Rate{400, 100, 1600}}
	tasks := map[string][]string{
		"economy": {"什么是异步推理？", "推理网关是什么意思", "你好", "用一句话介绍北京", "Translate reasonable into Chinese", "Is the service improved?", "What is an inference gateway?", "1+1 等于几", "翻译这段话", "请问，语义缓存是什么？"},
		"complex": {"请分析失败原因", "比较两种方案", "证明这个结论", "写出排序代码", "调试这个程序", "设计并发队列", "Debug a race condition", "Implement merge sort", "Compare two models", "推导时间复杂度", "排查服务超时", "诊断死锁", "Explain why the queue stalled", "Design a reliable gateway", "Prove this inequality", strings.Repeat("长", 81)},
	}
	correct, total := 0, 0
	for want, examples := range tasks {
		for _, text := range examples {
			total++
			_, got := choose(r, Chat{Messages: []Message{{"user", text}}})
			if got == want {
				correct++
			} else {
				t.Logf("%q: %s want %s", text, got, want)
			}
		}
	}
	t.Logf("routing labels %d/%d", correct, total)
	if correct != total {
		t.Error("路由选择不符合标注")
	}
}
