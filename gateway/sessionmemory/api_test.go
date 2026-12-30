package sessionmemory

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"github.com/jackc/pgx/v5/pgxpool"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
)

func key(i int) string { return fmt.Sprintf("00000000-0000-4000-8000-%012d", i) }

func TestSession(t *testing.T) {
	port := os.Getenv("SESSION_MEMORY_TEST_PORT")
	if port == "" {
		t.Skip("由 tests/session_memory.py 创建隔离实例")
	}
	ctx := context.Background()
	cfg, err := pgxpool.ParseConfig("postgres://nexus@127.0.0.1:" + port + "/postgres?sslmode=disable")
	if err != nil {
		t.Fatal(err)
	}
	cfg.ConnConfig.Password = os.Getenv("SESSION_MEMORY_TEST_PASSWORD")
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	run := func(sql string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	schema, err := os.ReadFile("schema.sql")
	if err != nil {
		t.Fatal(err)
	}
	run(string(schema))
	s := Scope{"tenant", "app", "owner", "order", "support", fmt.Sprintf("%x", sha256.Sum256(nil)), 1, 0}
	service := Service{DB: pool, Resolve: func(r *http.Request) (Scope, error) { return s, nil }}
	handler := service.Handler()
	run("insert into memory_scope values($1,'tenant','app','owner','order','support',1,0,now()+interval '1 day',true)", key(1))
	for i := 3; i <= 5; i++ {
		var ok bool
		err = pool.QueryRow(ctx, "select memory_propose($1,$2,'language','PREFERENCE',$3,$4,1,now()+interval '1 hour')", key(1), key(2), key(i), key(i+10)).Scan(&ok)
		if err != nil || !ok {
			t.Fatal(err, ok)
		}
	}
	item := key(2)
	request := func(op string, command, src int) *httptest.ResponseRecorder {
		path := "/me/memories"
		method := "GET"
		if op != "" {
			path += "/" + item
			if op == "delete" {
				method = "DELETE"
			} else {
				method = "POST"
				path += "/" + op
			}
		}
		r := httptest.NewRequest(method, path, nil)
		r.Header.Set("Idempotency-Key", key(command))
		r.Header.Set("If-Match", "1")
		if src != 0 {
			r.Header.Set("X-Memory-Source", key(src))
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		return w
	}
	recall := func(facts, summaries int) {
		t.Helper()
		raw, err := service.Recall(ctx, func(context.Context) (Scope, error) { return s, nil })
		var result struct{ Facts, Summaries []string }
		if err != nil || json.Unmarshal(raw, &result) != nil || len(result.Facts) != facts || len(result.Summaries) != summaries {
			t.Fatal(err, string(raw))
		}
	}
	recall(0, 0)
	if r := request("", 0, 0); r.Code != 200 || !strings.Contains(r.Body.String(), "PENDING") {
		t.Fatal(r.Code, r.Body.String())
	}
	s.Subject = "other"
	if request("confirm", 6, 3).Code != 403 {
		t.Fatal("跨主体")
	}
	s.Subject = "owner"
	if request("confirm", 6, 3).Code != 200 || request("confirm", 6, 3).Code != 200 || request("confirm", 6, 4).Code != 409 {
		t.Fatal("确认重投")
	}
	run("insert into memory_copy values($1,$2,'SUMMARY',now()+interval '1 day')", key(1), key(7))
	run("insert into memory_dependency values($1,$2,$3,1)", key(1), key(7), key(2))
	recall(1, 1)
	calls := 0
	if raw, err := service.Recall(ctx, func(context.Context) (Scope, error) {
		calls++
		tmp := s
		if calls == 2 {
			tmp.Authority++
		}
		return tmp, nil
	}); err == nil || raw != nil {
		t.Fatal("召回中撤权")
	}
	// 同一旧修订只有一个纠正能生效，撤回使用旧修订仍优先。
	codes := make(chan int, 2)
	for i := 4; i <= 5; i++ {
		go func() { codes <- request("correct", 20+i, i).Code }()
	}
	x, y := <-codes, <-codes
	if !(x == 200 && y == 409 || x == 409 && y == 200) {
		t.Fatal(x, y)
	}
	recall(1, 0)
	run("update memory_scope set recall=false")
	recall(0, 0)
	if r := request("delete", 30, 0); r.Code != 200 || !strings.Contains(r.Body.String(), "REVOKED") {
		t.Fatal(r.Code, r.Body.String())
	}
	if request("", 0, 0).Code != 403 {
		t.Fatal("控制水位滞后")
	}
	s.Through = 1
	if request("", 0, 0).Code != 403 {
		t.Fatal("水位相同但摘要错误")
	}
	if err := pool.QueryRow(ctx, "select memory_deletions($1)", key(1)).Scan(&s.Deletions); err != nil {
		t.Fatal(err)
	}
	if request("delete", 30, 0).Code != 200 || request("correct", 50, 5).Code != 409 {
		t.Fatal("删除后复活")
	}
	run("update memory_scope set recall=true")
	recall(0, 0)
	if _, err := pool.Exec(ctx, "insert into memory_dependency values($1,$2,$3,2)", key(1), key(7), key(2)); err == nil {
		t.Fatal("晚到派生")
	}
	run("create role witness; grant execute on function memory_clear(uuid,text,uuid,uuid,uuid) to witness")
	conn, err := pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	clear := func(ack any, want bool) {
		var ok bool
		err := conn.QueryRow(ctx, "select memory_clear($1,'SUMMARY',$2,$3,$4)", key(1), key(7), key(40), ack).Scan(&ok)
		if err != nil || ok != want {
			t.Fatal(err, ok)
		}
	}
	clear(nil, true)
	clear(key(41), false)
	if _, err = conn.Exec(ctx, "set session authorization witness"); err != nil {
		t.Fatal(err)
	}
	clear(key(41), true)
	clear(key(41), true)
	if _, err = conn.Exec(ctx, "reset session authorization"); err != nil {
		t.Fatal(err)
	}
	run("select memory_propose($1,$2,'currency','PREFERENCE',$3,$4,1,now()+interval '1 hour')", key(1), key(101), key(102), key(103))
	run("update memory_source set expires=now() where item=$1", key(101))
	var n int
	if err := pool.QueryRow(ctx, "select memory_sweep($1)", key(1)).Scan(&n); err != nil || n != 1 {
		t.Fatal(err, n)
	}
	if err := pool.QueryRow(ctx, "select memory_sweep($1)", key(1)).Scan(&n); err != nil || n != 0 {
		t.Fatal(err, n)
	}
	if !strings.Contains(request("", 0, 0).Body.String(), "EXPIRED") {
		t.Fatal("过期状态")
	}
	// 真实竞争撤回与纠正，纠正先拿到锁也必须随后被撤回。
	item = key(201)
	for i := 202; i <= 203; i++ {
		run("select memory_propose($1,$2,'timezone','PREFERENCE',$3,$4,1,now()+interval '1 hour')", key(1), item, key(i), key(i+10))
	}
	if request("confirm", 210, 202).Code != 200 {
		t.Fatal("新事实确认")
	}
	deleted := make(chan int, 1)
	go func() { deleted <- request("delete", 211, 0).Code }()
	go func() { codes <- request("correct", 212, 203).Code }()
	if code := <-deleted; code != 200 {
		t.Fatal(code)
	}
	if code := <-codes; code != 200 && code != 403 && code != 409 {
		t.Fatal(code)
	}
	s.Through = 2
	if err := pool.QueryRow(ctx, "select memory_deletions($1)", key(1)).Scan(&s.Deletions); err != nil {
		t.Fatal(err)
	}
	recall(0, 0)
	// 隔离恢复先禁用召回。缺边、错代及缺墓碑都不得开放。
	var pin string
	if err := pool.QueryRow(ctx, "select memory_restore_digest($1)", key(1)).Scan(&pin); err != nil {
		t.Fatal(err)
	}
	run("update memory_scope set recall=false")
	restore := func(authority int, want bool) {
		var opened bool
		if err := pool.QueryRow(ctx, "select memory_restore_open($1,$2,$3,$4,$5)", key(1), authority, s.Through, s.Deletions, pin).Scan(&opened); err != nil || opened != want {
			t.Fatal(err, opened)
		}
	}
	restore(2, false)
	restore(1, true)
	restore(1, false)
	run("update memory_scope set recall=false")
	run("delete from memory_dependency")
	restore(1, false)
	run("delete from memory_tombstone")
	restore(1, false)
	if request("", 0, 0).Code != 403 {
		t.Fatal("恢复数据遗漏删除记录")
	}
}
