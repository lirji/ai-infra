package main

import (
	"context"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestDecisionFiles(t *testing.T) {
	old := dir
	dir = t.TempDir()
	defer func() { dir = old; decisionPending.Store(0); decisionGaps.Store(0); decisionConflicts.Store(0) }()
	if err := recoverDecisions(); err != nil {
		t.Fatal(err)
	}
	v := decisionReceipt{ID: newRequestID(), Version: 1, Project: 1, Revision: 1, Created: time.Now().UTC()}
	if v.begin() != nil || v.begin() == nil || v.finish() == nil {
		t.Fatal("重复草稿或未知终态未拒绝")
	}
	decisionGaps.Store(0)
	if recoverDecisions() != nil || decisionGaps.Load() != 1 || decisionPending.Load() != 0 {
		t.Fatal("未决草稿不能重放")
	}
	v.Status = 200
	if err := v.finish(); err != nil {
		t.Fatal(err)
	}
	read, err := readDecision(v.path() + ".ready")
	if err != nil || read != v || decisionGaps.Load() != 0 || decisionPending.Load() != 1 {
		t.Fatal(read, err)
	}
	if os.WriteFile(v.path()+".ready", []byte("{}"), 0600) != nil {
		t.Fatal("破坏文件失败")
	}
	if _, err = readDecision(v.path() + ".ready"); err == nil {
		t.Fatal("损坏回执不能送审")
	}
	decisionPending.Store(10000)
	v.ID = newRequestID()
	if v.begin() == nil {
		t.Fatal("超限未拒绝")
	}
}

func TestDecisionDelivery(t *testing.T) {
	port := os.Getenv("NEXUS_TEST_LISTENER_PORT")
	if port == "" {
		t.Skip("仅测试临时 PostgreSQL")
	}
	ctx := context.Background()
	db, err := pgxpool.New(ctx, "host=127.0.0.1 user=nexus database=postgres sslmode=disable port="+port)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	v := decisionReceipt{ID: newRequestID(), Version: 1, Project: 1, Revision: 1, Node: "A", Model: "mock-chat", Source: "generation", Trace: "test", Status: 200, Created: time.Now().UTC().Add(-time.Hour).Truncate(time.Microsecond)}
	// 临时实例后续还有空流量断言，仅清理本用例产生的唯一编号。
	defer func() {
		if _, err := db.Exec(ctx, "delete from decision_log where id=$1", v.ID); err != nil {
			t.Error(err)
		}
	}()
	for i := 0; i < 2; i++ {
		if conflict, err := v.deliver(db); conflict || err != nil {
			t.Fatal(conflict, err)
		}
	}
	v.Status = 403
	if conflict, err := v.deliver(db); !conflict || err != nil {
		t.Fatal(conflict, err)
	}
	var ok bool
	if err = db.QueryRow(ctx, "select status=200 and created=$1 and route_revision=1 and receipt_version=1 from decision_log where id=$2", v.Created, v.ID).Scan(&ok); err != nil || !ok {
		t.Fatal(ok, err)
	}
	// 新旧回执均能对账；计量缺失时严禁推断为零费用。
	if err = db.QueryRow(ctx, "select shadow_observation is null from route_observation where id=$1", v.ID).Scan(&ok); err != nil || !ok {
		t.Fatal(err)
	}
	shadow := v
	shadow.ID = newRequestID()
	shadow.Status = 200
	shadow.Decision.Shadow = shadowObservation(strategy{}, Route{}, missingShadow, false, true, false)
	defer db.Exec(ctx, "delete from decision_log where id=$1", shadow.ID)
	for range 2 {
		if conflict, err := shadow.deliver(db); err != nil || conflict {
			t.Fatal(conflict, err)
		}
	}
	if err = db.QueryRow(ctx, "select shadow_observation->>'first'='missing' and not metered and known_nano is null from route_observation where id=$1", shadow.ID).Scan(&ok); err != nil || !ok {
		t.Fatal(ok, err)
	}
	shadow.Decision.Shadow = shadowObservation(strategy{}, Route{}, reservedShadow, false, true, true)
	if conflict, err := shadow.deliver(db); err != nil || !conflict {
		t.Fatal(conflict, err)
	}
	shadow.ID = newRequestID()
	shadow.Decision.Shadow = "{}"
	if _, err := shadow.deliver(db); err == nil {
		t.Fatal("空观察未被拒绝")
	}

}
