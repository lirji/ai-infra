package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

// 轮转顺序不能依赖 Go map 的遍历顺序。等待退避的条目不能挡住其他项目。
func TestBatchFairness(t *testing.T) {
	q := jobs{all: map[string]batch{}}
	add := func(id string, p int, created, next int64) {
		q.all[id] = batch{Created: created, Owner: ticketOwner{Project: p}, Items: []itemResult{{State: queued, Next: next}}}
	}
	add("one", 1, 1, 0)
	add("late", 2, 4, 0)
	add("early", 2, 2, 0)
	add("paused", 3, 1, 100)
	add("four", 4, 1, 0)
	for _, want := range []string{"one", "early", "four", "one", "early"} {
		got, _ := q.pick(90)
		if got != want {
			t.Fatalf("want %s got %s", want, got)
		}
		q.lastProject = q.all[got].Owner.Project
	}
	if got, _ := q.pick(100); got != "paused" {
		t.Fatal(got)
	}
}

// Go 路由器也会将 HEAD 交给 GET，探测列表不得生成空批次。
func TestReadOnlyBatchList(t *testing.T) {
	fixture(t, "mock", "mock-chat")
	q, err := openJobs(t.TempDir()+"/jobs.db", "test-only")
	if err != nil {
		t.Fatal(err)
	}
	defer q.db.Close()
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/batches", q.handle)
	for _, method := range []string{"HEAD", "GET"} {
		r := httptest.NewRequest(method, "/v1/batches", nil)
		r.Header.Set("Authorization", "Bearer test")
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != 200 || len(q.all) != 0 || w.Header().Get("Cache-Control") != "no-store" {
			t.Fatalf("%s status=%d rows=%d", method, w.Code, len(q.all))
		}
	}
}

// 模拟跨进程恢复。原记录不可由错误令牌读取；重开后不能重新领取状态未知的条目。
func TestDurableAttempt(t *testing.T) {
	path := t.TempDir() + "/jobs.db"
	q, err := openJobs(path, "test-only")
	if err != nil {
		t.Fatal(err)
	}
	j := batch{Owner: ticketOwner{"key", 1, 1, "mock"}, Created: time.Now().Unix(), Items: []itemResult{{State: queued, Attempts: 1, ID: "previous", Error: "circuit_open"}, {State: queued}}}
	if err = q.save("one", j); err != nil {
		t.Fatal(err)
	}
	_, active, index, err := q.claim()
	if err != nil {
		t.Fatal(err)
	}
	first := active.Items[index]
	if first.ID == "" || first.ID == "previous" || first.Attempts != 2 || first.Error != "" {
		t.Fatal(first)
	}
	if err = q.db.Close(); err != nil {
		t.Fatal(err)
	}
	if other, e := openJobs(path, "wrong"); e == nil {
		other.db.Close()
		t.Fatal("错误令牌允许访问")
	}
	q, err = openJobs(path, "test-only")
	if err != nil {
		t.Fatal(err)
	}
	defer q.db.Close()
	_, restored, index, err := q.claim()
	if err != nil || index != 1 || restored.Items[0].ID != first.ID || restored.Items[0].State != uncertain || restored.Items[1].ID == first.ID {
		t.Fatal(index, restored.Items, err)
	}
}
