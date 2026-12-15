package main

import (
	"context"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestBreakerEpoch(t *testing.T) {
	now := time.Now()
	var b breaker
	old := b.begin()
	for range 3 {
		b.complete(b.begin(), fault, now)
	}
	b.complete(old, healthy, now)
	if b.ready(now) || b.state(now) != "open" {
		t.Fatal("过期成功覆盖熔断")
	}
	later := now.Add(cooldown)
	if !b.ready(later) || b.state(later) != "half_open" {
		t.Fatal("未进入试探")
	}
	probe := b.begin()
	if b.ready(later) {
		t.Fatal("重复试探")
	}
	b.complete(probe, neutral, later)
	if !b.ready(later) {
		t.Fatal("取消后无法试探")
	}
	b.complete(b.begin(), fault, later)
	if b.ready(later) {
		t.Fatal("试探失败未重新熔断")
	}
	later = later.Add(cooldown)
	b.complete(b.begin(), healthy, later)
	if b.state(later) != "closed" || b.failures != 0 {
		t.Fatal("无法恢复")
	}
}

func TestAdaptiveRouting(t *testing.T) {
	p := newPool()
	for i := range 3 {
		p.health(i, true)
	}
	p.nodes[0].Latency = 500
	p.nodes[1].Latency = 5
	p.nodes[2].Latency = 1
	p.nodes[1].Calls = 1
	r := Rules{Project: 1, A: 1, B: 1, Strategy: "adaptive"}
	i, end := p.selectNode(r, Chat{})
	if i != 1 {
		t.Fatal("慢副本或已排空副本被选中")
	}
	end(limited)
	p.health(1, true)
	i, end = p.selectNode(r, Chat{})
	if i != 0 {
		t.Fatal("健康探针绕过熔断")
	}
	end(healthy)
	p.health(0, false)
	if i, _ = p.selectNode(r, Chat{}); i != -1 {
		t.Fatal("没有可用副本时必须拒绝")
	}
}

func TestTraceContext(t *testing.T) {
	traceContext := func(value string) (string, string) {
		span, header := startRequest(context.Background(), value, "test")
		defer span.End()
		return span.SpanContext().TraceID().String(), header
	}
	trace := strings.Repeat("a", 32)
	parent := "00-" + trace + "-0123456789abcdef-01"
	id, next := traceContext(parent)
	if id != trace || next == parent || !parentPattern.MatchString(next) {
		t.Fatal("未接续上游链路")
	}
	for _, invalid := range []string{"", parent + "!", strings.Replace(parent, trace, strings.Repeat("0", 32), 1), strings.Replace(parent, "0123456789abcdef", strings.Repeat("0", 16), 1)} {
		id, next = traceContext(invalid)
		if id == trace || strings.Trim(id, "0") == "" || !parentPattern.MatchString(next) {
			t.Fatal("非法上下文未隔离")
		}
	}
}

func TestRollout(t *testing.T) {
	r := Route{Project: 1, Revision: 8, Baseline: 7, Provider: "openai", Model: "gpt-4.1", Stable: "gpt-4.1-mini", Percent: 20}
	if !r.validRollout() {
		t.Fatal("合法灰度未通过")
	}
	hits := 0
	for i := range 10000 {
		key := strconv.Itoa(i)
		actual := r.forKey(key)
		if r.forKey(key) != actual {
			t.Fatal("同一密钥路由不稳定")
		}
		if actual.Revision == 8 && actual.Model == r.Model {
			hits++
		} else if actual.Revision != 7 || actual.Model != r.Stable {
			t.Fatal("模型与版本不一致")
		}
	}
	if hits < 1800 || hits > 2200 {
		t.Fatal(hits)
	}
	r.Percent = 100
	if r.validRollout() {
		t.Fatal("非法双版本")
	}
	r.Percent = 50
	r.Stable = ""
	if r.validRollout() {
		t.Fatal("缺少基线")
	}
}

func TestModelWindowRecovery(t *testing.T) {
	const key = "test/window"
	cloud.Lock()
	delete(cloud.states, key)
	cloud.Unlock()
	done, _ := permit(key)
	done(fault)
	var pending []func(result)
	for range 4 {
		release, busy := permit(key)
		if busy || release == nil {
			t.Fatal("提前拒绝")
		}
		pending = append(pending, release)
	}
	if r, busy := permit(key); r != nil || !busy {
		t.Fatal("未限制")
	}
	other, busy := permit(key + "2")
	if busy || other == nil {
		t.Fatal("跨模型影响")
	}
	other(healthy)
	for _, r := range pending {
		r(healthy)
	}
	if cloud.states[key].capacity() != 5 {
		t.Fatal("窗口未恢复")
	}
}
