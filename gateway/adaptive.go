package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"regexp"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode/utf8"
)

// 控制面下发每 Token 的纳美元单价，避免浮点误差。
type Rate struct{ Input, Cached, Output int64 }
type performance struct {
	ms int64
	n  int
	at time.Time
}

var history = struct {
	sync.Mutex
	data map[string]performance
}{data: map[string]performance{}}

// 流式与普通请求的完整生成时间不可直接比较。
func modelKey(r Route, stream bool) string {
	return fmt.Sprintf("%d/%s/%d/%t", r.Project, r.Provider, r.Revision, stream)
}
func observe(r Route, stream bool, ms int64) {
	history.Lock()
	defer history.Unlock()
	k := modelKey(r, stream)
	if _, found := history.data[k]; !found && len(history.data) >= 128 {
		for k := range history.data {
			delete(history.data, k)
			break
		}
	}
	p := history.data[k]
	if time.Since(p.at) > 5*time.Minute {
		p = performance{}
	}
	if p.n > 0 {
		ms = (3*p.ms + ms) / 4
	}
	history.data[k] = performance{ms, p.n + 1, time.Now()}
}
func latency(r Route, stream bool) int64 {
	history.Lock()
	defer history.Unlock()
	p := history.data[modelKey(r, stream)]
	if p.n < 3 || time.Since(p.at) > 5*time.Minute {
		return 0
	}
	return p.ms
}
func (r Route) stableRoute() Route {
	r.Disabled, r.NoStream, r.ContextLimit = r.BaseDisabled, r.BaseNoStream, r.BaseLimit
	r.Revision, r.Model, r.Price = r.Baseline, r.Stable, r.BasePrice
	return r
}

var complexTask = regexp.MustCompile(`(?i)\bnull\b|整除|净变化|先.{1,32}再|撤销|推理|分析|证明|概率|不放回|条件期望|排列组合|代码|比较|设计|调试|解释原因|对比|推导|排查|诊断|复杂度|\b(debug|reason|compare|implement|analy[sz]e|prove|diagnose|design|explain\s+why)\b`)

// 完整匹配的定义问答优先于主题中的关键词，英文按词边界匹配。
// “不用代码块”约束输出格式，不代表要求编写程序。
var noFence = regexp.MustCompile("(?:不要|不用|无需|禁止|不加|不使用)代码块")

func needsReasoning(c Chat) bool {
	if len(c.Messages) != 1 {
		return true
	}
	text := c.Messages[0].Content
	if strings.HasPrefix(intent(text), "definition:") {
		return false
	}
	return utf8.RuneCountInString(text) > 80 || complexTask.MatchString(noFence.ReplaceAllString(text, ""))
}

// 只允许候选桶退回已发布的稳定版，绝不扩大灰度流量。
func choose(r Route, c Chat) (Route, string) {
	if r.Baseline == 0 || r.Revision == r.Baseline || (r.Provider != "openai" && r.Provider != "mock") {
		return r, "fixed"
	}
	base := r.stableRoute()
	fast, strong := base, r
	if r.Provider == "openai" {
		if r.Price.Input == 0 || base.Price.Input == 0 {
			return r, "fixed"
		}
		if r.Price.Input+r.Price.Output < base.Price.Input+base.Price.Output {
			fast, strong = r, base
		}
	}
	if !needsReasoning(c) {
		return fast, "economy"
	}
	a, b := latency(fast, c.Stream), latency(strong, c.Stream)
	if a > 0 && b > 0 && b > 2*a+500 {
		return fast, "latency"
	}
	return strong, "complex"
}

// 封闭的 FAQ 意图语法保留主题与操作。未识别文本仅允许逐字复用。
var definition = regexp.MustCompile(`^[ 　]*(?:请问[，,]?[ 　]*)?(请介绍一下|请解释一下|解释一下|介绍一下|请解释|什么是|什么叫|啥是)?[ 　]*(语义缓存|语义缓存机制|模型路由|智能路由|异步推理|推理网关|大语言模型|大模型|向量数据库|限流|熔断|微服务|人工智能|机器学习|深度学习|负载均衡|分布式追踪|RAG|LLM|AI)[ 　]*(是什么|是什么东西|是什么意思|的定义|的含义|指什么|是啥|有什么含义)?[ 　]*[？?。]?[ 　]*$`)

func intent(text string) string {
	m := definition.FindStringSubmatch(text)
	if m == nil {
		// 用途和原理仅复用已知 FAQ 主题，不将自由文本直接折叠到同一键。
		task, topic, _ := taskScope(text)
		if task == "purpose" || task == "mechanism" {
			if parts := definition.FindStringSubmatch(topic); parts != nil && parts[2] == topic {
				return task + ":" + topic
			}
		}
		return "exact:" + text
	}
	if m[1] == "" && m[3] == "" {
		return "exact:" + text
	}
	topic := m[2]
	switch topic {
	case "LLM":
		topic = "大语言模型"
	case "AI":
		topic = "人工智能"
	case "语义缓存机制":
		topic = "语义缓存"
	}
	return "definition:" + topic
}

type cacheKey [32]byte

func fingerprint(k Key, r Route, c Chat) cacheKey {
	return scopedFingerprint(k, r, c, nil)
}

// 人工反馈收紧某个意图时，内存和 Redis 同样退回逐字匹配，避免绕开向量阈值。
func scopedFingerprint(k Key, r Route, c Chat, feedback map[string]float64) cacheKey {
	text := c.Messages[0].Content
	group := intent(text)
	task, _, _ := strings.Cut(group, ":")
	if feedback[task] > 0 {
		group = "exact:" + text
	}
	b, _ := json.Marshal([]any{k.Project, k.ID, r.Provider, r.Model, r.Revision, r.GuardVersion, c.Max, group})
	return sha256.Sum256(b)
}

type answer struct {
	// 热度仅在本机维护，不序列化到共享缓存，不参与计费。
	touched      time.Time
	heat         uint8
	Choices      json.RawMessage
	Until        time.Time
	Tokens, Nano int64
	Priced       bool
}

var answers = struct {
	sync.Mutex
	data map[cacheKey]answer
}{data: map[cacheKey]answer{}}
var hits, misses, savedTokens, savedNano, evicted, unpriced, smartCalls atomic.Int64

// 每 30 秒未使用则权重减半，旧热点不会长期占用空间。
func (a answer) popularity(now time.Time) uint8 {
	return a.heat >> (max(now.Sub(a.touched), 0) / (30 * time.Second))
}

func lookup(id cacheKey) (answer, bool) {
	answers.Lock()
	defer answers.Unlock()
	a, ok := answers.data[id]
	now := time.Now()
	if ok && now.Before(a.Until) {
		a.heat = min(a.popularity(now), 30) + 1
		a.touched = now
		answers.data[id] = a
		return a, true
	}
	delete(answers.data, id)

	return answer{}, false
}
func remember(id cacheKey, r Route, e Event, body []byte) answer {
	if len(body) > 32768 || e.Input == nil || e.Output == nil {
		return answer{}
	}
	var v struct{ Choices json.RawMessage }
	var options []struct {
		Message Message
		Finish  string `json:"finish_reason"`
	}
	if json.Unmarshal(body, &v) != nil || json.Unmarshal(v.Choices, &options) != nil || len(options) != 1 || options[0].Finish != "stop" || options[0].Message.Role != "assistant" || options[0].Message.Content == "" || contamination.MatchString(options[0].Message.Content) {
		return answer{}
	}
	a := answer{Choices: v.Choices, Tokens: int64(*e.Input + *e.Output), Until: time.Now().Add(5 * time.Minute)}
	if r.Provider == "openai" && r.Price.Input > 0 && e.Cached != nil {
		a.Priced = true
		a.Nano = int64(*e.Input-*e.Cached)*r.Price.Input + int64(*e.Cached)*r.Price.Cached + int64(*e.Output)*r.Price.Output
	}
	warmLocal(id, a)
	return a
}

// 共享命中回填本机，沿用已验证载荷的原始截止时间，迟到的旧结果不能覆盖更新的答案。
func warmLocal(id cacheKey, a answer) {
	if len(a.Choices) == 0 || len(a.Choices) > 32768 || !time.Now().Before(a.Until) {
		return
	}
	answers.Lock()
	defer answers.Unlock()
	previous, exists := answers.data[id]
	if exists && !a.Until.After(previous.Until) {
		return
	}
	now := time.Now()
	a.touched, a.heat = now, 1
	if !exists && len(answers.data) >= 256 {
		// 优先回收过期项；热度相同时淘汰最久未使用的答案。
		var victim cacheKey
		var oldest time.Time
		var cold uint8
		for k, v := range answers.data {
			if !now.Before(v.Until) {
				victim = k
				break
			}
			weight := v.popularity(now)
			if oldest.IsZero() || weight < cold || (weight == cold && v.touched.Before(oldest)) {
				victim, oldest, cold = k, v.touched, weight
			}
		}
		delete(answers.data, victim)
		evicted.Add(1)
	}
	answers.data[id] = a
}

// 缓存命中也消耗严格模式的 RPM，但没有新的上游用量和美元预留。
func serveHit(w http.ResponseWriter, a answer, rules Rules, rid, parent string) {
	if rules.Strict {
		b, _ := json.Marshal(map[string]any{"id": rid, "project": rules.Project, "generation": rules.Generation})
		status := internal("cache-hit", b, nil, parent)
		if status == 429 {
			fail(w, 429, "quota_exhausted")
			return
		}
		if status != 200 {
			fail(w, 503, "quota_unavailable")
			return
		}
	}
	hits.Add(1)
	savedTokens.Add(a.Tokens)
	w.Header().Set("X-Nexus-Cache", "hit")
	w.Header().Set("X-Saved-Tokens", fmt.Sprint(a.Tokens))
	if a.Priced {
		savedNano.Add(a.Nano)
		w.Header().Set("X-Saved-Nanousd", fmt.Sprint(a.Nano))
	} else {
		unpriced.Add(1)
	}
	writeJSON(w, 200, map[string]any{"id": "chatcmpl-" + rid, "object": "chat.completion", "created": time.Now().Unix(), "model": alias, "choices": a.Choices, "usage": map[string]int{"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}})
}

// 流式按上游首字延迟调度，扣除本地排队和准入。缺测时跳过，保持审计中的端到端耗时不变。
func observeSuccess(r Route, stream bool, first *int64, before, total int64) {
	if stream {
		if first == nil || *first < before {
			return
		}
		total = max(1, *first-before)
	}
	observe(r, stream, total)
}
