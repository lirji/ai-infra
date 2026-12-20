package main

import (
	"context"
	"errors"
	"fmt"

	"github.com/jackc/pgx/v5/pgxpool"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

func TestSharedCoordinators(t *testing.T) {
	db := os.Getenv("NEXUS_TEST_BATCH_DB")
	if !strings.HasPrefix(db, "nexus_batch_test_") {
		t.Skip("需要隔离数据库")
	}
	fixture(t, "mock", "mock-chat")
	t.Setenv("NEXUS_WORKER_TOKEN", "worker-test")
	open := func() *jobs {
		q, e := sharedJobs(db, "test-only")
		if e != nil {
			t.Fatal(e)
		}
		t.Cleanup(q.pool.Close)
		return q
	}
	left, right := open(), open()
	t.Run("调度连接耗尽仍能汇总心跳", func(t *testing.T) {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		cfg := left.pool.Config()
		cfg.MaxConns = 1
		db, err := pgxpool.NewWithConfig(ctx, cfg)
		if err != nil {
			t.Fatal(err)
		}
		defer db.Close()
		for range left.pool.Config().MaxConns {
			conn, err := left.pool.Acquire(ctx)
			if err != nil {
				t.Fatal(err)
			}
			defer conn.Release()
		}
		seen.Lock()
		seen.at["test-heartbeat"] = time.Now()
		seen.Unlock()
		refreshHeartbeats(ctx, db)
		seen.Lock()
		delete(seen.at, "test-heartbeat")
		seen.Unlock()
		if onlineWorkers() < 1 {
			t.Fatal("跨节点读取失败")
		}
	})
	id := strings.Repeat("a", 64)
	result := make(chan int, 2)
	for _, q := range []*jobs{left, right} {
		go func() {
			err := q.scoped("POST", id, Key{ID: "test", Project: 1}, func(v *jobs) error {
				status, _, _ := v.apply(httptest.NewRequest("POST", "/", nil), id, batchInput{Prompts: []string{"private-data"}, Max: 32}, Key{ID: "test", Project: 1}, Route{Revision: 1, Provider: "mock"})
				if status != 202 {
					return errors.New("提交失败")
				}
				return nil
			})
			if err != nil {
				result <- 503
			} else {
				result <- 202
			}
		}()
	}
	for range 2 {
		if <-result != 202 {
			t.Fatal("幂等失败")
		}
	}
	if err := right.scoped("GET", "", Key{ID: "test", Project: 1}, func(v *jobs) error {
		if len(v.all) != 0 || len(v.summaries) != 1 || v.summaries[0].Total != 1 {
			return errors.New("列表读取了密文或缺少进度")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	var data []byte
	if e := left.pool.QueryRow(context.Background(), "select payload from batch_cipher where id=$1", id).Scan(&data); e != nil || strings.Contains(string(data), "private-data") {
		t.Fatal("加密失败", e)
	}
	if q, e := sharedJobs(db, "wrong"); e == nil {
		q.pool.Close()
		t.Fatal("错误密钥应拒绝")
	}
	type res struct {
		status int
		a      any
	}
	ch := make(chan res, 2)
	for i, q := range []*jobs{left, right} {
		go func() { s, a := q.transition("claim", assignment{Node: []string{"one", "two"}[i]}); ch <- res{s, a} }()
	}
	x, y := <-ch, <-ch
	if x.status == 204 {
		x, y = y, x
	}
	if x.status != 200 || y.status != 204 {
		t.Fatal(x, y)
	}
	old := x.a.(assignment)
	expire := func() {
		if e := right.scoped("item", id, Key{}, func(v *jobs) error { return v.expire(time.Now().Unix() + 60) }); e != nil {
			t.Fatal(e)
		}
	}
	expire()
	s, r := open().transition("claim", assignment{Node: "three"})
	if s != 200 {
		t.Fatal(s)
	}
	next := r.(assignment)
	if next.ID == old.ID {
		t.Fatal("旧编号被复用")
	}
	if s, _ := left.transition("dispatch", old); s != 409 {
		t.Fatal(s)
	}
	if s, _ := right.transition("dispatch", next); s != 200 {
		t.Fatal(s)
	}
	if e := left.scoped("item", id, Key{}, func(v *jobs) error {
		if e := v.expire(time.Now().Unix() + 60); e != nil {
			t.Fatal(e)
		}
		return errors.New("模拟回滚")
	}); e == nil {
		t.Fatal("事务未回滚")
	}
	if s, _ := right.transition("renew", next); s != 200 {
		t.Fatal(s)
	}
	expire()
	if s, _ := left.transition("claim", assignment{Node: "four"}); s != 204 {
		t.Fatal("重复派发", s)
	}
	if e := open().scoped("item", id, Key{}, func(v *jobs) error {
		item := v.all[id].Items[0]
		if item.State != uncertain || item.ID != next.ID {
			return errors.New("终态丢失")
		}
		return nil
	}); e != nil {
		t.Fatal(e)
	}

	// 超过旧上限后，两个项目仍应轮转。同项目先领优先批次。
	for i := 1; i <= 160; i++ {
		key := Key{ID: fmt.Sprint("owner", i), Project: 1 + i%2}
		bid := fmt.Sprintf("%064x", i)
		err := left.scoped("POST", bid, key, func(v *jobs) error {
			priority := 0
			if i >= 159 {
				priority = 1
			}
			status, _, _ := v.apply(httptest.NewRequest("POST", "/", nil), bid, batchInput{Priority: priority, Prompts: []string{"test"}, Max: 32}, key, Route{Revision: 1, Provider: "openai"})
			if status != 202 {
				return fmt.Errorf("排队失败 %d", status)
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	got := map[string]bool{}
	for i := 0; i < 2; i++ {
		status, task := right.transition("claim", assignment{Node: fmt.Sprintf("test%d", i)})
		if status != 200 {
			t.Fatal(status)
		}
		got[task.(assignment).Batch] = true
	}
	if !got[fmt.Sprintf("%064x", 159)] || !got[fmt.Sprintf("%064x", 160)] {
		t.Fatal("轮转或优先级错误", got)
	}

	// 仅原密钥和同一版本可以重投出站前失败。重复请求和未知结果均拒绝。
	if err := left.scoped("item", id, Key{}, func(v *jobs) error {
		j := v.all[id]
		j.Items = append(j.Items, itemResult{ID: "preflight", State: jobFailed, Replay: true, Error: "circuit_open"})
		j.Input.Prompts = append(j.Input.Prompts, "extra")
		return v.save(id, j)
	}); err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct {
		key     string
		index   int
		attempt string
		want    int
	}{{"other", 1, "preflight", 404}, {"test", 0, next.ID, 409}, {"test", 1, "preflight", 202}, {"test", 1, "preflight", 409}} {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/", strings.NewReader(fmt.Sprintf(`{"index":%d,"attempt":"%s"}`, test.index, test.attempt)))
		left.replay(w, r, id, Key{Project: 1, ID: test.key}, Route{Revision: 1})
		if w.Code != test.want {
			t.Fatal("重投状态错误", w.Code, test.want)
		}
	}
}
