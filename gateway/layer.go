package main

import (
	"context"
	"encoding/json"
	"fmt"
	"github.com/redis/go-redis/v9"
	"os"
	"sync/atomic"
	"time"
)

var l2 *redis.Client
var cacheFaults, merged atomic.Int64

// Sentinel 通过订阅和重新发现切换主库。缓存超时沿用单节点边界，禁止隐式重试写请求。
func sentinelCache(pass string) *redis.Client {
	return redis.NewFailoverClient(&redis.FailoverOptions{
		MasterName: "nexus-cache", SentinelAddrs: []string{"127.0.0.1:46481", "127.0.0.1:46482", "127.0.0.1:46483"},
		Password: pass, SentinelPassword: pass, DialTimeout: 200 * time.Millisecond,
		ReadTimeout: 200 * time.Millisecond, WriteTimeout: 200 * time.Millisecond,
		MaxRetries: -1, PoolSize: 16, ContextTimeoutEnabled: true,
	})
}

func initLayer() {
	if pass := os.Getenv("NEXUS_REDIS_PASSWORD"); pass != "" {
		if os.Getenv("NEXUS_CACHE_MODE") == "sentinel" {
			l2 = sentinelCache(pass)
			return
		}
		l2 = redis.NewClient(&redis.Options{Addr: "127.0.0.1:46379", Password: pass, DialTimeout: 200 * time.Millisecond, ReadTimeout: 200 * time.Millisecond, WriteTimeout: 200 * time.Millisecond, MaxRetries: -1, PoolSize: 16, ContextTimeoutEnabled: true})
	}
}
func cacheName(k cacheKey) string { return fmt.Sprintf("nexus:v2:%x", k) }
func sharedAnswer(ctx context.Context, k cacheKey) (answer, bool) {
	if l2 == nil || vectors == nil {
		return answer{}, false
	}
	name := cacheName(k)
	b, e := l2.Get(ctx, name).Bytes()
	if e != nil {
		if e != redis.Nil {
			cacheFaults.Add(1)
		}
		return answer{}, false
	}
	return decodeShared(name, b)
}

// 普通读取和合并等待共用密文校验与绝对过期时间。
func decodeShared(name string, b []byte) (answer, bool) {
	raw, e := vectors.box.Open(nil, nil, b, []byte(name))
	var a answer
	if e != nil || json.Unmarshal(raw, &a) != nil || !time.Now().Before(a.Until) {
		cacheFaults.Add(1)
		return answer{}, false
	}
	return a, true
}
func rememberShared(ctx context.Context, k cacheKey, a answer) {
	if l2 == nil || vectors == nil || len(a.Choices) == 0 {
		return
	}
	name := cacheName(k)
	raw, _ := json.Marshal(a)
	if ttl := time.Until(a.Until); ttl > 0 {
		e := l2.Set(ctx, name, vectors.box.Seal(nil, nil, raw, []byte(name)), ttl).Err()
		if e != nil {
			cacheFaults.Add(1)
		}
	}
}

// 只合并显式允许缓存的请求。等待者没有拿到已完成结果时返回忙，禁止替原请求再出站。
func coalesce(ctx context.Context, k cacheKey, id string) (answer, string, func()) {
	noop := func() {}
	if l2 == nil || vectors == nil {
		return answer{}, "", noop
	}
	if a, ok := sharedAnswer(ctx, k); ok {
		return a, "redis", noop
	}
	name := cacheName(k)
	lock := name + ":flight"
	got, e := l2.SetNX(ctx, lock, id, 40*time.Second).Result()
	if e != nil {
		cacheFaults.Add(1)
		return answer{}, "", noop
	}
	if got {
		unlock := func() {
			c, cancel := context.WithTimeout(context.Background(), 250*time.Millisecond)
			defer cancel()
			if l2.Eval(c, "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) end return 0", []string{lock}, id).Err() != nil {
				cacheFaults.Add(1)
			}
		}
		if a, ok := sharedAnswer(ctx, k); ok {
			return a, "redis", unlock
		}
		return answer{}, "", unlock
	}
	a, source := waitShared(ctx, name, lock)
	return a, source, noop
}

// 等待已在生成的结果。未填充就解锁、超时或读取失败均拒绝再次生成。
func waitShared(ctx context.Context, name, lock string) (answer, string) {
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return answer{}, "busy"
		case <-ticker.C:
			// 一次读取结果和占位，避免锁刚释放时重复往返。等待者绝不接管生成。
			values, err := l2.MGet(ctx, name, lock).Result()
			if err != nil {
				cacheFaults.Add(1)
				return answer{}, "busy"
			}
			if payload, ok := values[0].(string); ok {
				if a, valid := decodeShared(name, []byte(payload)); valid {
					merged.Add(1)
					return a, "merged"
				}
			}
			if values[1] == nil {
				return answer{}, "busy"
			}
		}
	}
}
