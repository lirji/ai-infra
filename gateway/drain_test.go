package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"
	"time"
)

func TestProjectQueueReserve(t *testing.T) {
	g := scheduler{active: 2, limit: 2}
	for range 2 {
		g.pending = append(g.pending, &ticket{project: 1, ready: make(chan struct{})})
	}
	if g.enter(context.Background(), 1) || len(g.pending) != 2 {
		t.Fatal("单项目耗尽等待队列")
	}
	g.last = 1
	done := make(chan bool, 1)
	go func() { done <- g.enter(context.Background(), 2) }()
	deadline := time.Now().Add(80 * time.Millisecond)
	for {
		g.Lock()
		n := len(g.pending)
		g.Unlock()
		if n == 3 {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("第二项目未获得保留名额")
		}
		time.Sleep(time.Millisecond)
	}
	g.release()
	if !<-done {
		t.Fatal("跨项目轮转失败")
	}
}

func TestDrainKeepsInflight(t *testing.T) {
	old := current.Swap(&Snapshot{Until: time.Now().Unix() + 60})
	defer func() { draining.Store(false); current.Store(old) }()
	started, release := make(chan struct{}), make(chan struct{})
	mux := http.NewServeMux()
	mux.HandleFunc("/ready", ready)
	mux.HandleFunc("/work", func(w http.ResponseWriter, r *http.Request) { close(started); <-release; io.WriteString(w, "complete") })
	srv := httptest.NewServer(mux)
	defer srv.Close()
	result := make(chan string, 1)
	go func() {
		r, err := http.Get(srv.URL + "/work")
		if err != nil {
			result <- err.Error()
			return
		}
		defer r.Body.Close()
		b, _ := io.ReadAll(r.Body)
		result <- string(b)
	}()
	<-started
	done := make(chan error, 1)
	go func() { done <- drainGateway(srv.Config, 60*time.Millisecond) }()
	for !draining.Load() {
		time.Sleep(time.Millisecond)
	}
	w := httptest.NewRecorder()
	ready(w, httptest.NewRequest("GET", "/ready", nil))
	time.Sleep(90 * time.Millisecond)
	close(release)
	if w.Code != 503 || <-result != "complete" || <-done != nil {
		t.Fatal("摘除时在途请求中断")
	}
}

func TestTenantQueueIsolation(t *testing.T) {
	g := scheduler{active: 2, limit: 2, lastTenant: "a"}
	for i, name := range []string{"a", "a", "b", "b"} {
		g.pending = append(g.pending, &ticket{project: i + 1, tenant: name, ready: make(chan struct{})})
		if i == 1 && g.enterTenant(context.Background(), 5, "a") {
			t.Fatal("同租户新增项目绕过队列限制")
		}
	}
	for _, want := range []int{3, 1, 4, 2} {
		g.release()
		if g.last != want {
			t.Fatalf("租户轮转顺序异常 %d", g.last)
		}
	}
}

func TestRollingCapacity(t *testing.T) {
	for mask, want := range [][]int{nil, {0}, {1}, {0, 1}, {2}, {0, 2}, {1, 2}, {0, 1}} {
		got := servingNodes([3]bool{mask&1 != 0, mask&2 != 0, mask&4 != 0})
		if !slices.Equal(got, want) {
			t.Fatalf("节点状态 %d, 选中 %v, 预期 %v", mask, got, want)
		}
	}
}

func TestSpareCannotImpersonatePrimary(t *testing.T) {
	t.Setenv("NEXUS_ROLLING_SPARE", "1")
	t.Setenv("NEXUS_SECONDARY", "1")
	if nodeName() != "C" {
		t.Fatal("临时副本身份不独立")
	}
	old := current.Swap(&Snapshot{Until: time.Now().Unix() + 60})
	defer current.Store(old)
	w := httptest.NewRecorder()
	ready(w, httptest.NewRequest("GET", "/ready", nil))
	if w.Code != 503 || w.Header().Get("X-Nexus-Spare") != "" {
		t.Fatal("未完成预热即接流")
	}
}

func TestRecoveryRequiresConsecutiveChecks(t *testing.T) {
	var gate recoveryGate
	for i, ok := range []bool{true, true, false, false, true, false, true, true} {
		gate.observe(ok)
		if gate.ready() != (i == 1 || i == 7) {
			t.Fatal("恢复状态错误", i)
		}
	}
	if gate.isolated.Load() != 1 {
		t.Fatal("重复计算隔离")
	}
}
