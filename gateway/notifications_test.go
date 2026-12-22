package main

import (
	"context"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"os"
	"strings"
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

// 仅由隔离库实验在两个独立进程运行。没有外部供应商凭据、模型请求或推理入口。
func TestPolicyReplica(t *testing.T) {
	base, port := os.Getenv("NEXUS_TEST_POLICY_BASE"), os.Getenv("NEXUS_TEST_LISTENER_PORT")
	if base == "" || port == "" {
		t.Skip("独立数据库")
	}
	if !strings.HasPrefix(base, "http://127.0.0.1:") {
		t.Fatal("仅允许回环")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	conn, err := pgxpool.New(ctx, "host=127.0.0.1 user=nexus database=postgres sslmode=disable port="+port)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	platform = conn
	control = base + "/internal/v1/"
	t.Setenv("NEXUS_PROVIDER", "openai")
	t.Setenv("NEXUS_LIVE", "1")
	// 独立进程同时上报真实心跳，验证重启后的确认版本与在线版本收敛。
	go pulse(conn)
	syncSnapshots(ctx)
}
