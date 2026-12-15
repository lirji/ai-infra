package main

import (
	"testing"
	"time"
)

func TestHeartbeatFreshness(t *testing.T) {
	now := time.Now()
	local := map[string]time.Time{"a": now, "old": now.Add(-7 * time.Second)}
	remote := map[string]time.Time{"a": now.Add(-time.Second), "b": now.Add(-5 * time.Second), "clock": now.Add(time.Hour)}
	if activeCount(now, local, remote) != 2 {
		t.Fatal("重复或过期心跳被计入")
	}
	if activeCount(now.Add(time.Second), local, remote) != 1 {
		t.Fatal("集群心跳未按原时间过期")
	}
	if activeCount(now.Add(6*time.Second), local, remote) != 0 {
		t.Fatal("不可因读取失败续期")
	}
}

func TestBusySlotsDoNotHideWorkerLoss(t *testing.T) {
	now := time.Now()
	if activeCount(now, map[string]time.Time{"node": now, "node-s1": now}, map[string]time.Time{"node-s2": now}) != 1 {
		t.Fatal("并发执行槽不能充当独立节点")
	}
}
