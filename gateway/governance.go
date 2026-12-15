package main

import (
	"regexp"

	"sync"
	"sync/atomic"
	"time"
)

// 熔断按物理上游隔离。仅下一条业务请求能试探，不发后台付费请求。
type breaker struct {
	failures                  int
	active, window, successes int
	until                     time.Time
	probing                   bool
	epoch                     uint64
}

type result int

const (
	neutral result = iota
	healthy
	fault
	limited
)
const cooldown = 15 * time.Second

var opens, blocked, noReplica, quotaDenied atomic.Int64

func (b *breaker) state(now time.Time) string {
	if b.until.IsZero() {
		return "closed"
	}
	if now.Before(b.until) {
		return "open"
	}
	return "half_open"
}
func (b *breaker) ready(now time.Time) bool { return !b.probing && !now.Before(b.until) }
func (b *breaker) begin() uint64 {
	b.probing = !b.until.IsZero()
	return b.epoch
}

// 打开前已经发出的旧请求不得覆盖试探结果。客户端取消不计为模型故障。
func (b *breaker) complete(epoch uint64, outcome result, now time.Time) {
	if epoch != b.epoch {
		return
	}
	probe := b.probing
	b.probing = false
	switch outcome {
	case healthy:
		b.failures = 0
		b.until = time.Time{}
	case fault, limited:
		b.failures++
		if probe || b.failures >= 3 || outcome == limited {
			b.until = now.Add(cooldown)
			b.epoch++
			opens.Add(1)
		}
	}
}

var cloud = struct {
	sync.Mutex
	states map[string]*breaker
}{states: make(map[string]*breaker)}

// 上游按模型独立退让。失败减半，成功完成一个窗口后再加一，取消不计入。
func (b *breaker) capacity() int {
	if b.window == 0 {
		return 8
	}
	return b.window
}
func (b *breaker) adjust(r result) {
	switch r {
	case fault, limited:
		b.window = max(1, b.capacity()/2)
		b.successes = 0
	case healthy:
		b.successes++
		if b.successes >= b.capacity() {
			b.window = min(8, b.capacity()+1)
			b.successes = 0
		}
	}
}

var modelPressure atomic.Int64

func permit(provider string) (func(result), bool) {
	cloud.Lock()
	defer cloud.Unlock()
	b := cloud.states[provider]
	if b == nil {
		b = &breaker{}
		cloud.states[provider] = b
	}
	if !b.ready(time.Now()) {
		return nil, false
	}
	if b.active >= b.capacity() {
		modelPressure.Add(1)
		return nil, true
	}
	b.active++
	epoch := b.begin()
	return func(r result) {
		cloud.Lock()
		defer cloud.Unlock()
		b.active--
		if b.epoch == epoch {
			b.adjust(r)
		}
		b.complete(epoch, r, time.Now())
	}, false
}

// 仅接续格式有效的 v00 链路，始终重新生成出站跨度。请求编号仍独立生成。
var parentPattern = regexp.MustCompile("^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")

// 仅作选路提示，最终准入仍由 permit 在锁内确认。
func congested(r Route) bool {
	cloud.Lock()
	defer cloud.Unlock()
	b := cloud.states[r.Provider+"/"+r.Model]
	return b != nil && (b.active >= b.capacity() || !b.ready(time.Now()))
}
