package main

import (
	"context"
	"encoding/json"
	"io"
	"os"
	"time"
)

// 单机推理池由受信采集器原子替换只读快照。未配置时兼容外部模型网关。
type poolSnapshot struct {
	Epoch       int64
	SampledAt   int64
	Expires     int64
	State       string
	Devices     int
	Expected    int
	FreeMiB     int64
	FloorMiB    int64
	TenantLimit int
}

func readPoolSnapshot(path string, now int64) (poolSnapshot, bool) {
	var sample poolSnapshot
	file, err := os.Open(path)
	if err != nil {
		return sample, false
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Size() > 4096 {
		return sample, false
	}
	input := &io.LimitedReader{R: file, N: 4097}
	decoder := json.NewDecoder(input)
	decoder.DisallowUnknownFields()
	if decoder.Decode(&sample) != nil || decoder.Decode(new(any)) != io.EOF || input.N == 0 {
		return sample, false
	}
	return sample, sample.Epoch > 0 && sample.SampledAt > 0 && sample.SampledAt <= now && now < sample.Expires &&
		sample.State == "ACTIVE" && sample.Expected > 0 && sample.Devices == sample.Expected &&
		sample.FloorMiB > 0 && sample.FreeMiB >= sample.FloorMiB && sample.TenantLimit > 0 && sample.TenantLimit < maxSlots
}

// 移卡、停用和代际变化均拒绝新准入。排队完成后重新采样，不抢占已计费的请求。
func (g *scheduler) admitWork(ctx context.Context, r Rules, c Chat) func() {
	path := os.Getenv("NEXUS_POOL_SNAPSHOT")
	if path == "" {
		return g.admitReserved(ctx, r, c)
	}
	first, ok := readPoolSnapshot(path, time.Now().Unix())
	_, internal := ctx.Value(ownerContext{}).(ticketOwner)
	if !ok || r.Tenant == "" || (internal || backgroundProject(r.Project)) && os.Getenv("NEXUS_INTERACTIVE_RESERVE") == "" {
		return nil
	}
	leave := g.admitReserved(ctx, r, c)
	if leave == nil {
		return nil
	}
	last, ok := readPoolSnapshot(path, time.Now().Unix())
	g.Lock()
	over := g.tenants[r.Tenant] > last.TenantLimit
	g.Unlock()
	if !ok || first.Epoch != last.Epoch || last.SampledAt < first.SampledAt || over || ctx.Err() != nil {
		leave()
		return nil
	}
	return leave
}
