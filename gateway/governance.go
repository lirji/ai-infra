package main

import (
	"crypto/rand"
	"encoding/hex"
	"regexp"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// 熔断按物理上游隔离。仅下一条业务请求能试探，不发后台付费请求。
type breaker struct {
	failures int
	until    time.Time
	probing  bool
	epoch    uint64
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

func permit(provider string) func(result) {
	cloud.Lock()
	defer cloud.Unlock()
	b := cloud.states[provider]
	if b == nil {
		b = &breaker{}
		cloud.states[provider] = b
	}
	if !b.ready(time.Now()) {
		return nil
	}
	epoch := b.begin()
	return func(r result) {
		cloud.Lock()
		defer cloud.Unlock()
		b.complete(epoch, r, time.Now())
	}
}

// 仅接续格式有效的 v00 链路，始终重新生成出站跨度。请求编号仍独立生成。
var parentPattern = regexp.MustCompile("^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")

func traceContext(parent string) (string, string) {
	trace, flags := "", "00"
	if m := parentPattern.FindStringSubmatch(parent); m != nil && strings.Trim(m[1], "0") != "" && strings.Trim(m[2], "0") != "" {
		trace, flags = m[1], m[3]
	} else {
		var id [16]byte
		rand.Read(id[:])
		trace = hex.EncodeToString(id[:])
	}
	var span [8]byte
	rand.Read(span[:])
	return trace, "00-" + trace + "-" + hex.EncodeToString(span[:]) + "-" + flags
}
