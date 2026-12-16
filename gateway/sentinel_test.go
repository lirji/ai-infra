package main

import (
	"context"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"
)

// 仅在接入前的独立缓存上验证切换。复用长连接，确认写入从新主读回。
func TestSentinelTransition(t *testing.T) {
	if os.Getenv("NEXUS_SENTINEL_DRILL") != "1" {
		t.Skip("需要隔离演练环境")
	}
	secret, err := os.ReadFile("/run/secrets/cache-password")
	if err != nil {
		t.Fatal(err)
	}
	pass := string(secret)
	client := sentinelCache(pass)
	defer client.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
	defer cancel()
	key := fmt.Sprintf("nexus:probe:%d", time.Now().UnixNano())
	if err := client.Set(ctx, key, "old", time.Minute).Err(); err != nil {
		t.Fatal(err)
	}
	defer client.Del(ctx, key)
	if n, err := client.Wait(ctx, 1, time.Second).Result(); err != nil || n != 1 {
		t.Fatal("复制未确认", n, err)
	}
	fmt.Println("REPLICA_SYNC")
	before := time.Now()
	for ctx.Err() == nil {
		if v, err := client.Get(ctx, key).Result(); err == nil && v == "old" {
			info, err := client.Info(ctx, "server").Result()
			if err == nil && strings.Contains(info, "tcp_port:46382") {
				if err = client.Set(ctx, key, "new", time.Minute).Err(); err == nil && client.Get(ctx, key).Val() == "new" {
					t.Log("新主确认", time.Since(before))
					return
				}
			}
		}
		time.Sleep(250 * time.Millisecond)
	}
	t.Fatal("主节点切换超时")
}
