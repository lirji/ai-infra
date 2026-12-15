package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"sync"
	"testing"
	"time"
)

func TestIndependentDelivery(t *testing.T) {
	oldDir, oldURL := dir, control
	defer func() { dir, control = oldDir, oldURL; retries = map[string]deliveryRetry{}; backlog.Store(0) }()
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
		b, _ := io.ReadAll(r.Body)
		id := string(b)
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
		if err := os.WriteFile(dir+"/"+id+".ready", []byte(id), 0600); err != nil {
			t.Fatal(err)
		}
	}
	replay()
	replay()
	if backlog.Load() != 1 || isolated.Load() != 2 || calls["c"] != 1 || calls["b"] != 1 || calls["a"] != 1 {
		t.Fatal(calls)
	}
	retries = map[string]deliveryRetry{}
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
