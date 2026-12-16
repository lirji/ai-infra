package main

import (
	"context"
	"errors"
	"github.com/jackc/pgx/v5/pgxpool"
	"io"
	"os"
	"testing"
	"time"
)

func TestPressureDrainAndRecover(t *testing.T) {
	g := scheduler{active: 8}
	g.adjust(true, false)
	if g.capacity() != 8 {
		t.Fatal("单次峰值不能降低并发")
	}
	g.adjust(true, false)
	if g.capacity() != 4 {
		t.Fatal("持续满载应减半")
	}
	ticket := &ticket{ready: make(chan struct{})}
	g.pending = append(g.pending, ticket)
	for range 4 {
		g.release()
	}
	select {
	case <-ticket.ready:
		t.Fatal("收缩期间提前放行")
	default:
	}
	g.release()
	select {
	case <-ticket.ready:
	default:
		t.Fatal("收缩后应恢复调度")
	}
	g.adjust(false, true)
	g.adjust(false, true)
	if g.capacity() != 2 {
		t.Fatal("最低并发保护失效")
	}
	for range 4 {
		g.adjust(false, false)
	}
	if g.capacity() != 2 {
		t.Fatal("恢复过快")
	}
	for range 40 {
		g.adjust(false, false)
	}
	if g.capacity() != 8 {
		t.Fatal("恢复上限错误")
	}
}

// 使用本机真实数据库耗尽业务池，确认探测与短等待互不干扰。只执行连接检查。
func TestPoolIsolation(t *testing.T) {
	if testing.Short() || os.Getenv("NEXUS_TEST_POOL") != "1" {
		t.Skip()
	}
	cfg, err := pgxpool.ParseConfig("postgres://nexus@127.0.0.1:19432/nexus?sslmode=disable")
	if err != nil {
		t.Fatal(err)
	}
	cfg.ConnConfig.Password = os.Getenv("DB_PASSWORD")
	cfg.MaxConns = 1
	ctx, cancel := context.WithTimeout(t.Context(), 4*time.Second)
	defer cancel()
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	held, err := pool.Acquire(ctx)
	if err != nil {
		t.Fatal("未连接本地数据库")
	}
	defer held.Release()
	probe, err := probePool(pool)
	if err != nil {
		t.Fatal(err)
	}
	defer probe.Close()
	if err := probe.Ping(ctx); err != nil {
		t.Fatal(err)
	}
	q := jobs{pool: pool}
	before := time.Now()
	err = q.scoped("GET", "", Key{}, func(*jobs) error { t.Fatal("池满时不应执行"); return nil })
	if err == nil || time.Since(before) > time.Second || pool.Stat().CanceledAcquireCount() != 1 {
		t.Fatal("等待未受限", err)
	}
}

func TestRecoveryWakesPending(t *testing.T) {
	first := &ticket{project: 1, ready: make(chan struct{})}
	second := &ticket{project: 2, ready: make(chan struct{})}
	g := scheduler{active: 2, limit: 2, last: 1, pending: []*ticket{first, second}}
	for range 5 {
		g.adjust(false, false)
	}
	select {
	case <-second.ready:
	default:
		t.Fatal("扩容应立即按项目轮转唤醒等待者")
	}
	if g.count() != 3 || len(g.pending) != 1 {
		t.Fatal("扩容名额错误")
	}
	g.release()
	if g.count() != 3 || len(g.pending) != 0 {
		t.Fatal("释放时未交接名额")
	}
}

func TestSlowAcquires(t *testing.T) {
	if slowAcquires(0, 0) || slowAcquires(1, time.Second) || slowAcquires(3, 149*time.Millisecond) || !slowAcquires(3, 150*time.Millisecond) {
		t.Fatal("等待时长窗口边界错误")
	}
}

type probeSequence struct {
	calls int
	first error
}

func (s *probeSequence) Ping(ctx context.Context) error {
	s.calls++
	if s.calls == 1 {
		return s.first
	}
	return nil
}
func TestReadinessRetries(t *testing.T) {
	for _, e := range []error{io.EOF, context.DeadlineExceeded, context.Canceled, errors.New("denied")} {
		seq := &probeSequence{first: e}
		err := checkReadiness(seq)
		if e == io.EOF {
			if err != nil || seq.calls != 2 {
				t.Fatal("断连重建失败")
			}
		} else if err != e || seq.calls != 1 {
			t.Fatal("故障被隐藏")
		}
		before := seq.calls
		if checkReadiness(seq) != nil || seq.calls == before {
			t.Fatal("复用了上次结果")
		}
	}
}

func TestPressureTenantAndStrictProject(t *testing.T) {
	g := scheduler{limit: 2}
	a := Rules{Tenant: "one", Project: 1}
	b := Rules{Tenant: "one", Project: 2}
	c := Rules{Tenant: "two", Project: 3}
	if !g.admit(t.Context(), a, Chat{}) || g.admit(t.Context(), b, Chat{}) || !g.admit(t.Context(), c, Chat{}) {
		t.Fatal("收缩期间租户隔离失效")
	}
	g.leave(a)
	g.leave(c)
	g.limit = maxSlots
	a.Strict = true
	a.Parallel = 1
	if !g.admit(t.Context(), a, Chat{}) || g.admit(t.Context(), a, Chat{}) || !g.admit(t.Context(), b, Chat{}) {
		t.Fatal("项目并发限制失效")
	}
	g.leave(a)
	g.leave(b)
	if g.count() != 0 || len(g.projects)+len(g.tenants) != 0 {
		t.Fatal("计数未释放")
	}
}

func TestShortPriorityAndAging(t *testing.T) {
	for _, age := range []time.Duration{0, 70 * time.Millisecond} {
		g := scheduler{active: 8}
		big := &ticket{project: 1, long: true, since: time.Now().Add(-age), ready: make(chan struct{})}
		g.pending = append(g.pending, big)
		for range 5 {
			g.pending = append(g.pending, &ticket{project: 1, ready: make(chan struct{})})
		}
		for i := 0; i < 4; i++ {
			g.release()
			select {
			case <-big.ready:
				if age == 0 && i < 3 {
					t.Fatal("短请求未优先")
				}
			default:
				if age > 0 || i == 3 {
					t.Fatal("长请求饥饿")
				}
			}
		}
	}
}
