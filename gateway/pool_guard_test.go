package main

import (
	"encoding/json"
	"os"
	"testing"
	"time"
)

func TestPoolGuard(t *testing.T) {
	path := t.TempDir() + "/sample"
	t.Setenv("NEXUS_POOL_SNAPSHOT", path)
	t.Setenv("NEXUS_INTERACTIVE_RESERVE", "2")
	now := time.Now().Unix()
	base := poolSnapshot{Epoch: 2, SampledAt: now, Expires: now + 60, State: "ACTIVE", Devices: 2, Expected: 2, FreeMiB: 100, FloorMiB: 50, TenantLimit: 2}
	write := func(s poolSnapshot) {
		b, _ := json.Marshal(s)
		if err := os.WriteFile(path, b, 0600); err != nil {
			t.Fatal(err)
		}
	}
	g := new(scheduler)
	enter := func(tenant string) func() { return g.admitWork(t.Context(), Rules{Tenant: tenant, Project: 1}, Chat{}) }
	if enter("slow") != nil {
		t.Fatal("缺快照仍接纳")
	}
	write(base)
	a, b := enter("slow"), enter("slow")
	if a == nil || b == nil || enter("slow") != nil {
		t.Fatal("租户配额失效")
	}
	c := enter("fast")
	if c == nil {
		t.Fatal("其他租户被慢请求阻塞")
	}
	for _, patch := range []func(*poolSnapshot){
		func(s *poolSnapshot) { s.Devices-- }, func(s *poolSnapshot) { s.FreeMiB = 0 }, func(s *poolSnapshot) { s.State = "DRAIN" },
		func(s *poolSnapshot) { s.Expires = now }, func(s *poolSnapshot) { s.SampledAt = now + 3600 },
	} {
		sample := base
		patch(&sample)
		write(sample)
		if enter("fast") != nil || g.count() != 3 {
			t.Fatal("停止线未阻断或抢占在途")
		}
	}
	a()
	b()
	c()
	if g.count() != 0 {
		t.Fatal("排空后仍占用")
	}
	write(base)
	if enter("") != nil {
		t.Fatal("无租户绕过限额")
	}
}

// 等待期间切换代际，旧票不得借新池继续出队。
func TestPoolQueueEpoch(t *testing.T) {
	path := t.TempDir() + "/sample"
	t.Setenv("NEXUS_POOL_SNAPSHOT", path)
	now := time.Now().Unix()
	sample := poolSnapshot{Epoch: 1, SampledAt: now, Expires: now + 60, State: "ACTIVE", Devices: 1, Expected: 1, FreeMiB: 100, FloorMiB: 10, TenantLimit: 2}
	write := func() {
		b, _ := json.Marshal(sample)
		if err := os.WriteFile(path, b, 0600); err != nil {
			t.Fatal(err)
		}
	}
	write()
	g := &scheduler{active: maxSlots}
	ctx := t.Context()
	result := make(chan func(), 1)
	go func() { result <- g.admitWork(ctx, Rules{Tenant: "tenant", Project: 1}, Chat{}) }()
	deadline := time.Now().Add(time.Second)
	for {
		g.Lock()
		queued := len(g.pending) > 0
		g.Unlock()
		if queued {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("未入队")
		}
		time.Sleep(time.Millisecond)
	}
	sample.Epoch++
	write()
	g.release()
	if <-result != nil || g.count() != maxSlots-1 {
		t.Fatal("旧代际出队或名额泄漏")
	}
}
