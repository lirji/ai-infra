package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/hex"
	"github.com/redis/go-redis/v9"
	"os"
	"strings"
	"testing"
	"time"
)

func TestLocalFailover(t *testing.T) {
	t.Setenv("NEXUS_LIVE", "")
	t.Setenv("NEXUS_PROVIDER", "vllm")
	t.Setenv("NEXUS_LOCAL_STANDBY", "sglang")
	r := Route{Project: 1, Model: alias, Provider: "vllm", Revision: 22}
	if _, ok := failoverLocal(r); ok {
		t.Fatal("健康时切换")
	}
	key := "vllm/" + alias
	cloud.Lock()
	old := cloud.states[key]
	cloud.states[key] = &breaker{until: time.Now().Add(time.Minute)}
	cloud.Unlock()
	defer func() { cloud.Lock(); defer cloud.Unlock(); cloud.states[key] = old }()
	alt, ok := failoverLocal(r)
	if !ok || alt.Provider != "sglang" {
		t.Fatal("未切换")
	}
	req, err := request(context.Background(), alt, Chat{Max: 12})
	if err != nil || req.URL.Host != "127.0.0.1:19113" || req.Header.Get("Authorization") != "" {
		t.Fatal("本地备份出口异常")
	}
	r.Disabled = true
	if _, ok := failoverLocal(r); ok {
		t.Fatal("绕过禁用")
	}
	r.Disabled = false
	t.Setenv("NEXUS_LOCAL_STANDBY", "openai")
	if _, ok := failoverLocal(r); ok {
		t.Fatal("越权切换外部渠道")
	}
	t.Setenv("NEXUS_LOCAL_STANDBY", "sglang")
	t.Setenv("NEXUS_LIVE", "1")
	if _, ok := failoverLocal(r); ok {
		t.Fatal("越过真实工作区边界")
	}
}
func TestAdaptiveSignals(t *testing.T) {
	if downstreamPressure(3, 3) || downstreamPressure(5, 2) || !downstreamPressure(4, 2) {
		t.Fatal("上游压力阈值")
	}
	for _, v := range []string{"", strings.Repeat("g", 64), strings.Repeat("1", 66)} {
		if _, ok := hotKey(v); ok {
			t.Fatal("非法指纹")
		}
	}
	if k, ok := hotKey(strings.Repeat("01", 32)); !ok || k[31] != 1 {
		t.Fatal("热点指纹")
	}
}

// 只使用显式指定的临时回环 Redis，随机工作区与密钥隔离并行测试。
func TestHotPreheatIsolated(t *testing.T) {
	addr := os.Getenv("NEXUS_TEST_REDIS_ADDR")
	if !strings.HasPrefix(addr, "127.0.0.1:") {
		t.Skip()
	}
	ctx := t.Context()
	prev, store := l2, vectors
	l2 = redis.NewClient(&redis.Options{Addr: addr})
	defer func() { l2.Close(); l2, vectors = prev, store }()
	var secret [32]byte
	rand.Read(secret[:])
	block, _ := aes.NewCipher(secret[:])
	box, _ := cipher.NewGCMWithRandomNonce(block)
	vectors = &vectorStore{box: box}
	t.Setenv("NEXUS_WORKSPACE", hex.EncodeToString(secret[:8]))
	var keys [4]cacheKey
	expiry := time.Now().Add(time.Minute)
	for i := range keys {
		k := &keys[i]
		rand.Read(k[:])
		a := answer{Choices: []byte(`[{"message":{"role":"assistant","content":"hello"},"finish_reason":"stop"}]`), Until: expiry}
		if i == 1 {
			a.Until = time.Now().Add(time.Second * 5)
		}
		rememberShared(ctx, *k, a)
		if i == 2 {
			l2.Set(ctx, cacheName(*k), "broken", time.Minute)
		}
		score := 2.0
		if i == 3 {
			score = 1
		}
		if err := l2.ZAdd(ctx, hotSet(time.Now()), redis.Z{Score: score, Member: hex.EncodeToString(k[:])}).Err(); err != nil {
			t.Fatal(err)
		}
	}
	preheat()
	for i, k := range keys {
		a, ok := lookup(k)
		if ok != (i == 0) || ok && !a.Until.Equal(expiry) {
			t.Fatalf("热点准入或有效期异常 %d", i)
		}
	}
}

// 隔离 Redis 验证等待者只消费持锁方提交的结果，未填充就解锁时禁止再次出站。
func TestMergeWaitIsolated(t *testing.T) {
	addr := os.Getenv("NEXUS_TEST_REDIS_ADDR")
	if !strings.HasPrefix(addr, "127.0.0.1:") {
		t.Skip()
	}
	prev, store := l2, vectors
	l2 = redis.NewClient(&redis.Options{Addr: addr})
	defer func() { l2.Close(); l2, vectors = prev, store }()
	var secret [32]byte
	rand.Read(secret[:])
	block, _ := aes.NewCipher(secret[:])
	box, _ := cipher.NewGCMWithRandomNonce(block)
	vectors = &vectorStore{box: box}
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	for _, fill := range []bool{false, true} {
		var k cacheKey
		rand.Read(k[:])
		_, source, unlock := coalesce(ctx, k, "owner")
		if source != "" {
			t.Fatal(source)
		}
		want := "busy"
		if fill {
			rememberShared(ctx, k, answer{Choices: []byte("[{}]"), Until: time.Now().Add(time.Minute)})
			want = "merged"
		}
		unlock()
		name := cacheName(k)
		if _, got := waitShared(ctx, name, name+":flight"); got != want || ctx.Err() != nil {
			t.Fatalf("got %s want %s", got, want)
		}
	}
}
