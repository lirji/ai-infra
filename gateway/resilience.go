package main

import (
	"context"
	"encoding/hex"
	"os"
	"sync/atomic"
	"time"

	"github.com/redis/go-redis/v9"
)

// 仅允许显式指定、部署同一 nexus-chat 模型的两个本地推理服务互备。
// 实际切换在请求构造、预算占位和出站之前，已送达的请求绝不重发。
func alternateLocal(r Route) string {
	primary := os.Getenv("NEXUS_PROVIDER")
	backup := os.Getenv("NEXUS_LOCAL_STANDBY")
	if os.Getenv("NEXUS_LIVE") == "1" || r.Project != 1 || r.Model != alias || primary != r.Provider || !r.permitsModel() || r.Baseline != 0 {
		return ""
	}
	if (primary == "vllm" && backup == "sglang") || (primary == "sglang" && backup == "vllm") {
		return backup
	}
	return ""
}
func failoverLocal(r Route) (Route, bool) {
	other := alternateLocal(r)
	if other == "" {
		return r, false
	}
	cloud.Lock()
	defer cloud.Unlock()
	b := cloud.states[r.Provider+"/"+r.Model]
	if b == nil || b.state(time.Now()) != "open" {
		return r, false
	}
	next := cloud.states[other+"/"+r.Model]
	if next != nil && (!next.ready(time.Now()) || next.active >= next.capacity()) {
		return r, false
	}
	r.Provider = other
	return r, true
}

// 容量判断以完整一秒的首部样本为准。少量慢请求和长流式响应不能单独触发减半。
var headerSamples, slowHeaders, headerPressure, preheated, failovers atomic.Int64

func observeHeader(ms int64) {
	headerSamples.Add(1)
	if ms >= 2000 {
		slowHeaders.Add(1)
	}
}
func downstreamPressure(samples, slow int64) bool { return samples >= 4 && slow*2 >= samples }

// Redis 只登记不可逆的完整授权域指纹。按分钟分桶且最多保留 64 项，过期不续命。
func hotSet(at time.Time) string {
	return "nexus:hot:v1:" + os.Getenv("NEXUS_WORKSPACE") + ":" + at.UTC().Format("200601021504")
}

var hotQueue = make(chan cacheKey, 128)

func hotHit(k cacheKey) {
	if l2 == nil || vectors == nil {
		return
	}
	select {
	case hotQueue <- k:
	default:
	}
}
func trackHot() {
	for k := range hotQueue {
		ctx, cancel := context.WithTimeout(context.Background(), 150*time.Millisecond)
		name := hotSet(time.Now())
		_, err := l2.Pipelined(ctx, func(pipe redis.Pipeliner) error {
			pipe.ZIncrBy(ctx, name, 1, hex.EncodeToString(k[:]))
			pipe.ZRemRangeByRank(ctx, name, 0, -65)
			pipe.Expire(ctx, name, 150*time.Second)
			return nil
		})
		cancel()
		if err != nil {
			cacheFaults.Add(1)
		}
	}
}
func hotKey(value string) (cacheKey, bool) {
	var k cacheKey
	if len(value) != 64 {
		return k, false
	}
	_, err := hex.Decode(k[:], []byte(value))
	return k, err == nil
}

// 仅从本工作区加密缓存回填最近两分钟有复用的答案。访问仍逐次检查项目、密钥、版本和反馈。
func preheat() {
	if l2 == nil || vectors == nil {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 500*time.Millisecond)
	defer cancel()
	for _, at := range []time.Time{time.Now(), time.Now().Add(-time.Minute)} {
		rows, err := l2.ZRevRangeByScore(ctx, hotSet(at), &redis.ZRangeBy{Min: "2", Max: "+inf", Count: 12}).Result()
		if err != nil {
			return
		}
		for _, v := range rows {
			k, ok := hotKey(v)
			if !ok {
				continue
			}
			if a, found := sharedAnswer(ctx, k); found && time.Until(a.Until) > 10*time.Second && time.Until(a.Until) <= 5*time.Minute {
				if _, valid := cleanAnswer(a); valid {
					warmLocal(k, a)
					preheated.Add(1)
				}
			}
		}
	}
}
