package main

import (
	"context"
	"github.com/jackc/pgx/v5"
	"os"
	"testing"
	"time"
)

// 仅由隔离库测试传入临时端口。断开订阅后仍应在重连时主动拉取。
func TestPolicyListener(t *testing.T) {
	port := os.Getenv("NEXUS_TEST_LISTENER_PORT")
	if port == "" {
		t.Skip("独立数据库")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	db, err := pgx.Connect(ctx, "host=127.0.0.1 user=nexus database=postgres sslmode=disable port="+port)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close(ctx)
	cfg := db.Config().Copy()
	cfg.RuntimeParams["application_name"] = "isolated-listener"
	wake := make(chan struct{}, 1)
	done := make(chan struct{})
	go func() { defer close(done); watchPolicy(ctx, cfg, wake) }()
	next := func() {
		select {
		case <-wake:
		case <-ctx.Done():
			t.Fatal("未收到通知")
		}
	}
	next()
	if _, err = db.Exec(ctx, "begin;update policy set version=version+1;rollback"); err != nil {
		t.Fatal(err)
	}
	select {
	case <-wake:
		t.Fatal("回滚发出通知")
	case <-time.After(100 * time.Millisecond):
	}
	if _, err = db.Exec(ctx, "update policy set version=version+1"); err != nil {
		t.Fatal(err)
	}
	next()
	if _, err = db.Exec(ctx, "select pg_terminate_backend(pid) from pg_stat_activity where datname=current_database() and application_name='isolated-listener'"); err != nil {
		t.Fatal(err)
	}
	next()
	if _, err = db.Exec(ctx, "update fleet set rpm=rpm+1 where project=1"); err != nil {
		t.Fatal(err)
	}
	next()
	cancel()
	<-done
}
