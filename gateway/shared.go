package main

import (
	"context"
	"errors"
	"os"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// 共享调度只支持带租约的工作节点。不可达时拒绝接单，禁止自动切换到分叉的本地队列。
func sharedJobs(database, secret string) (*jobs, error) {
	if secret == "" || os.Getenv("NEXUS_WORKER_TOKEN") == "" {
		return nil, errors.New("共享调度需要服务与工作令牌")
	}
	cfg, err := pgxpool.ParseConfig("postgres://nexus@127.0.0.1:19432/nexus?sslmode=disable")
	if err != nil {
		return nil, err
	}
	cfg.ConnConfig.Database = database
	cfg.ConnConfig.Password = os.Getenv("DB_PASSWORD")
	cfg.MaxConns = 4
	pool, err := pgxpool.NewWithConfig(context.Background(), cfg)
	if err != nil {
		return nil, err
	}
	box, err := jobCipher(secret)
	if err != nil {
		pool.Close()
		return nil, err
	}
	q := &jobs{pool: pool, box: box}
	if err = q.scoped("boot", "", Key{}, func(*jobs) error { return nil }); err != nil {
		pool.Close()
		return nil, err
	}
	return q, nil
}

func (q *jobs) maintain() error {
	return q.scoped("maintenance", "", Key{}, func(v *jobs) error {
		v.Lock()
		defer v.Unlock()
		now := time.Now().Unix()
		if err := v.expire(now); err != nil {
			return err
		}
		if err := v.prune(now); err != nil {
			return err
		}
		if v.tx != nil {
			var n, age, units int64
			if err := v.tx.QueryRow(v.ctx, "select coalesce(sum(waiting),0),coalesce(sum(work_units),0),greatest(0,$1::bigint-coalesce(min(birth),$1::bigint)) from batch_cipher where waiting>0", now).Scan(&n, &units, &age); err != nil {
				return err
			}
			batchQueueAge.Store(age)
			batchQueued.Store(n)
			batchPressure.Store(queuePressure(n, units, age))
		} else {
			v.observeQueue(now)
		}
		return nil
	})
}

// 只给同一尝试记录重试资格，跨节点读取时也不得覆盖终态。
func (q *jobs) allowRetry(a assignment, code string) error {
	return q.scoped("item", a.Batch, Key{}, func(v *jobs) error {
		v.Lock()
		defer v.Unlock()
		j := v.all[a.Batch].copy()
		if a.Index < 0 || a.Index >= len(j.Items) {
			return nil
		}
		t := &j.Items[a.Index]
		if t.ID != a.ID || t.State != running || t.Worker != a.Node || t.Until <= time.Now().Unix() {
			return nil
		}
		t.Error = code
		return v.save(a.Batch, j)
	})
}
