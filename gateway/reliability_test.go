package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"sync"
	"testing"
	"time"
)

func TestIndependentDelivery(t *testing.T) {
	oldDir, oldURL := dir, control
	defer func() { dir, control = oldDir, oldURL; testReceipts = newDeliveryQueue(); backlog.Store(0) }()
	dir = t.TempDir()
	for _, f := range []string{"batches.db", "c.ready.conflict", "d.started"} {
		if err := os.WriteFile(dir+"/"+f, nil, 0600); err != nil {
			t.Fatal(err)
		}
	}
	replay()
	if backlog.Load() != 0 || isolated.Load() != 1 || inProgress.Load() != 1 {
		t.Fatal("混合目录误计")
	}
	var mu sync.Mutex
	calls := map[string]int{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var event Event
		if err := json.NewDecoder(r.Body).Decode(&event); err != nil {
			t.Error(err)
		}
		id := event.ID
		mu.Lock()
		defer mu.Unlock()
		calls[id]++
		if id == "a" {
			w.WriteHeader(400)
		} else if id == "b" && calls[id] == 1 {
			w.WriteHeader(503)
		}
	}))
	defer srv.Close()
	control = srv.URL + "/"
	for _, id := range []string{"a", "b", "c"} {
		if err := save(Event{ID: id, Project: 1}, ".ready"); err != nil {
			t.Fatal(err)
		}
	}
	replay()
	replay()
	if backlog.Load() != 1 || isolated.Load() != 2 || calls["c"] != 1 || calls["b"] != 1 || calls["a"] != 1 {
		t.Fatal(calls)
	}
	testReceipts = newDeliveryQueue()
	replay()
	replay()
	if backlog.Load() != 0 || calls["b"] != 2 {
		t.Fatal(calls)
	}
}
func TestExpiryAndCancellation(t *testing.T) {
	q, e := openJobs(t.TempDir()+"/jobs", "test")
	if e != nil {
		t.Fatal(e)
	}
	defer q.db.Close()
	now := time.Now().Unix()
	j := batch{Created: now - 86400, Items: []itemResult{{State: leased, ID: "old", Worker: "w", Until: now + 3}, {State: queued}, {State: running}}}
	if q.save("old", j) != nil || q.prune(now) != nil {
		t.Fatal("保存失败")
	}
	v := q.all["old"]
	if v.Items[0].Error != "queue_expired" || v.Items[1].State != jobFailed || v.Items[2].State != running {
		t.Fatal(v)
	}
	j.Created = now
	if q.save("new", j) != nil {
		t.Fatal("保存失败")
	}
	status, _, _ := q.apply(httptest.NewRequest("DELETE", "/", nil), "new", batchInput{}, Key{}, Route{})
	if status != 200 || q.all["new"].Items[0].State != stopped || q.all["new"].Items[2].State != running {
		t.Fatal(status)
	}
	if s, _ := q.transition("dispatch", assignment{Node: "w", ID: "old", Batch: "new"}); s != 409 {
		t.Fatal(s)
	}
}

func TestInteractivePriorityBound(t *testing.T) {
	g := scheduler{active: 8}
	for i := range 5 {
		g.pending = append(g.pending, &ticket{project: 1, batch: i == 0, ready: make(chan struct{})})
	}
	batch := g.pending[0]
	for range 3 {
		g.release()
		select {
		case <-batch.ready:
			t.Fatal("交互优先失效")
		default:
		}
	}
	g.release()
	select {
	case <-batch.ready:
	default:
		t.Fatal("后台任务饥饿")
	}
}

// 校验真实模式的构造与拒绝路径，不向供应商发送测试凭证。
func TestLiveWorkspacePolicy(t *testing.T) {
	t.Setenv("NEXUS_LIVE", "1")
	t.Setenv("NEXUS_PROVIDER", "openai")
	t.Setenv("OPENAI_API_KEY", "only-for-constructing-a-request")
	fixture(t, "mock", "mock-chat")
	if got := simulate(false).Code; got != 403 {
		t.Fatal("模拟渠道仍可用", got)
	}
	route := Route{Project: 1, Provider: "openai", Model: "gpt-4.1"}
	c := Chat{Messages: []Message{{"user", "a"}, {"assistant", "b"}, {"user", "c"}}, Max: 2048}
	for range 3 {
		req, e := request(t.Context(), route, c)
		if e != nil || req.URL.Host != "api.openai.com" {
			t.Fatal(e)
		}
	}
	route.Project = 2
	if _, e := request(t.Context(), route, c); e == nil {
		t.Fatal("错误项目")
	}
	route.Project = 1
	c.Messages[0].Content = string(make([]byte, 16384))
	if _, e := request(t.Context(), route, c); e == nil {
		t.Fatal("输入超限")
	}
}
