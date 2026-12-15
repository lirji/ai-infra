package main

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"time"

	"github.com/jackc/pgx/v5"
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
	if err = q.transaction(func(*jobs) error { return nil }); err != nil {
		pool.Close()
		return nil, err
	}
	return q, nil
}

// 在同一行锁下读取权威快照。事务内使用临时对象，提交失败不会污染下一次读取。
// 队列上限 128 批，仅写回变更记录；大容量部署前需改为分区增量领取。
func (q *jobs) transaction(fn func(*jobs) error) error {
	if q.pool == nil {
		return fn(q)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 1500*time.Millisecond)
	defer cancel()
	return pgx.BeginFunc(ctx, q.pool, func(tx pgx.Tx) error {
		v := &jobs{box: q.box, all: map[string]batch{}, tx: tx, ctx: ctx}
		if err := tx.QueryRow(ctx, "select last_project from batch_cursor where id=1 for update").Scan(&v.lastProject); err != nil {
			return err
		}
		prev := v.lastProject
		rows, err := tx.Query(ctx, "select id,payload from batch_cipher limit 129")
		if err != nil {
			return err
		}
		defer rows.Close()
		for rows.Next() {
			var id string
			var data []byte
			if err = rows.Scan(&id, &data); err != nil {
				return err
			}
			raw, e := q.box.Open(nil, nil, data, []byte(id))
			if e != nil {
				return e
			}
			var j batch
			if err = json.Unmarshal(raw, &j); err != nil {
				return err
			}
			v.all[id] = j
		}
		if err = rows.Err(); err != nil {
			return err
		}
		if len(v.all) > 128 {
			return errors.New("批次容量异常")
		}
		if err = fn(v); err != nil {
			return err
		}
		if prev != v.lastProject {
			_, err = tx.Exec(ctx, "update batch_cursor set last_project=$1 where id=1", v.lastProject)
		}
		return err
	})
}

func (q *jobs) maintain() error {
	return q.transaction(func(v *jobs) error {
		v.Lock()
		defer v.Unlock()
		now := time.Now().Unix()
		if err := v.expire(now); err != nil {
			return err
		}
		if err := v.prune(now); err != nil {
			return err
		}
		v.observeQueue(now)
		return nil
	})
}

// 只给同一尝试记录重试资格，跨节点读取时也不得覆盖终态。
func (q *jobs) allowRetry(a assignment, code string) error {
	return q.transaction(func(v *jobs) error {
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
