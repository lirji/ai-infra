package main

import (
	"context"
	"sync"
	"testing"
)

// 并发后台争抢不应超额，交互仍可获得保留名额，收缩不抢占在途。
func TestPoolReserve(t *testing.T) {
	t.Setenv("NEXUS_INTERACTIVE_RESERVE", "3")
	t.Setenv("NEXUS_BACKGROUND_PROJECTS", "100")
	g := new(scheduler)
	ctx := context.WithValue(t.Context(), ownerContext{}, ticketOwner{})
	var group sync.WaitGroup
	leaves := make(chan func(), 32)
	for i := range 32 {
		group.Add(1)
		go func() {
			defer group.Done()
			if leave := g.admitWork(ctx, Rules{Project: i + 1}, Chat{}); leave != nil {
				leaves <- leave
			}
		}()
	}
	group.Wait()
	if len(leaves) != maxSlots-3 || g.admitWork(t.Context(), Rules{Project: 100}, Chat{}) != nil {
		t.Fatal("后台过量")
	}
	for range 3 {
		leave := g.admitWork(t.Context(), Rules{Project: 99}, Chat{})
		if leave == nil {
			t.Fatal("交互保留失效")
		}
		leaves <- leave
	}
	g.adjust(true, true)
	if g.count() != maxSlots || g.admitWork(ctx, Rules{}, Chat{}) != nil {
		t.Fatal("压力下不应抢占或新增")
	}
	close(leaves)
	for leave := range leaves {
		leave()
	}
	if g.count() != 0 || g.background != 0 {
		t.Fatal("排空失败")
	}
	canceled, cancel := context.WithCancel(ctx)
	cancel()
	if g.admitWork(canceled, Rules{}, Chat{}) != nil || g.background != 0 {
		t.Fatal("取消泄漏额度")
	}
	for _, v := range []string{"-1", "0", "bad", "8"} {
		t.Setenv("NEXUS_INTERACTIVE_RESERVE", v)
		if g.admitWork(ctx, Rules{}, Chat{}) != nil {
			t.Fatal("配置无效仍进入后台")
		}
	}
}
