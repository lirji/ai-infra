package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"github.com/jackc/pgx/v5"
	"net/http"
	"time"
)

func ownerHash(id string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(id))) }

// 与密文同一行更新调度索引，确保故障后租约与结果不会分离。
func (q *jobs) persist(id string, j batch, data []byte) error {
	var next, lease *int64
	var node *string
	var waiting, failures, unknown, successful, active int
	work := 0
	for i, v := range j.Items {
		switch v.State {
		case queued:
			waiting++
			// 每 512 输入字节或输出预算计一份工作量，避免大请求挤占轻量任务。
			work += max(1, (len(j.Input.Prompts[i])+j.Input.Max+511)/512)
			if next == nil || v.Next < *next {
				next = &v.Next
			}
		case running, leased:
			active++
			node = &v.Worker
			lease = &v.Until
		case succeeded:
			successful++
		case jobFailed:
			failures++
		case uncertain:
			unknown++
		}
	}
	if node != nil {
		next = nil
	}
	if _, ok := q.all[id]; !ok || q.reindex {
		if _, e := q.tx.Exec(q.ctx, "insert into batch_lane(project) values($1) on conflict do nothing", j.Owner.Project); e != nil {
			return e
		}
	}
	_, e := q.tx.Exec(q.ctx, `insert into batch_cipher(id,payload,project,owner_hash,birth,expires,priority,eligible,worker,lease_end,waiting,failed,uncertain,work_units,item_count,succeeded_count,finished_count,summary_token)
 values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,gen_random_uuid())
 on conflict(id) do update set payload=excluded.payload,project=excluded.project,owner_hash=excluded.owner_hash,
 birth=excluded.birth,expires=excluded.expires,priority=excluded.priority,eligible=excluded.eligible,worker=excluded.worker,
 lease_end=excluded.lease_end,waiting=excluded.waiting,failed=excluded.failed,uncertain=excluded.uncertain,work_units=excluded.work_units,
 item_count=excluded.item_count,succeeded_count=excluded.succeeded_count,finished_count=excluded.finished_count,summary_token=excluded.summary_token`,
		id, data, j.Owner.Project, ownerHash(j.Owner.Key), j.Created, max(j.RetainUntil, j.Created+int64(lifetime/time.Second)), j.Input.Priority, next, node, lease, waiting, failures, unknown, work, len(j.Items), successful, len(j.Items)-waiting-active)
	if e == nil && failures+unknown > 0 {
		for i, t := range j.Items {
			if t.State != jobFailed && t.State != uncertain {
				continue
			}
			if _, e = q.tx.Exec(q.ctx, "insert into dead_letter(batch_id,item,attempt,project,reason) values($1,$2,$3,$4,$5) on conflict do nothing", id, i, t.ID, j.Owner.Project, t.Error); e != nil {
				return e
			}
		}
	}
	return e
}

func (q *jobs) load(query string, args ...any) error {
	rows, e := q.tx.Query(q.ctx, query, args...)
	if e != nil {
		return e
	}
	defer rows.Close()
	for rows.Next() {
		var id string
		var data []byte
		if e = rows.Scan(&id, &data); e != nil {
			return e
		}
		if e = q.decodeBatch(id, data); e != nil {
			return e
		}
	}
	return rows.Err()
}

// 进度索引与旧版密文来自同一快照，避免两次查询间发生重复或遗漏。
func (q *jobs) loadSummaries(k Key, now int64) error {
	rows, err := q.tx.Query(q.ctx, `select id,birth,coalesce(item_count,0),coalesce(finished_count,0),
 coalesce(succeeded_count,0),uncertain,case when item_count is null then payload end
 from batch_cipher where project=$1 and owner_hash=$2 and expires>$3`, k.Project, ownerHash(k.ID), now)
	if err != nil {
		return err
	}
	defer rows.Close()
	for rows.Next() {
		var m batchSummary
		var data []byte
		if err = rows.Scan(&m.ID, &m.Created, &m.Total, &m.Finished, &m.Succeeded, &m.Unknown, &data); err != nil {
			return err
		}
		if data == nil {
			q.summaries = append(q.summaries, m)
			continue
		}
		if err = q.decodeBatch(m.ID, data); err != nil {
			return err
		}
	}
	return rows.Err()
}

// 正常路径只读取候选密文。按工作节点去重，按项目短锁轮转，续租和提交只锁单批。
func (q *jobs) scoped(op, id string, k Key, fn func(*jobs) error) error {
	if q.pool == nil {
		return fn(q)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2500*time.Millisecond)
	defer cancel()
	// 限制新提交、列表查询和领取对连接的等待，续租和结算仍使用完整事务预算。
	acquiring := ctx
	if op == "POST" || op == "GET" || op == "claim" {
		var stop context.CancelFunc
		acquiring, stop = context.WithTimeout(ctx, 350*time.Millisecond)
		defer stop()
	}
	conn, err := q.pool.Acquire(acquiring)
	if err != nil {
		return err
	}
	defer conn.Release()
	return pgx.BeginFunc(ctx, conn, func(tx pgx.Tx) error {
		v := &jobs{box: q.box, all: map[string]batch{}, tx: tx, ctx: ctx}
		now := time.Now().Unix()
		var e error
		switch op {
		case "claim":
			if _, e = tx.Exec(ctx, "select pg_advisory_xact_lock(7601,hashtext($1))", id); e != nil {
				return e
			}
			var busy bool
			if e = tx.QueryRow(ctx, "select exists(select from batch_cipher where worker=$1)", id).Scan(&busy); e != nil {
				return e
			}
			if !busy {
				e = v.load(`with lane as (select l.project from batch_lane l where exists(
     select from batch_ready b where b.project=l.project and b.eligible<=$1 and b.expires>$1)
     order by l.served,l.project limit 1 for update skip locked)
     select b.id,b.payload from lane join batch_ready r using(project) join batch_cipher b on b.id=r.id and b.project=r.project
     where b.eligible<=$1 and b.expires>$1 order by (b.priority=1 or b.birth<=$1-30) desc,b.birth,b.id limit 1 for update of b skip locked`, now)
			}
		case "POST":
			if _, e = tx.Exec(ctx, "select pg_advisory_xact_lock(7602,$1)", k.Project); e != nil {
				return e
			}
			// 到期但仍有执行中或待过期条目的批次会延长保留时间，也要计入容量。
			if e = tx.QueryRow(ctx, `select count(*),count(*) filter(where owner_hash=$3)
             from batch_cipher where project=$1 and (expires>$2 or worker is not null or waiting>0)`,
				k.Project, now, ownerHash(k.ID)).Scan(&v.projectCount, &v.ownerCount); e != nil {
				return e
			}
			e = v.load("select id,payload from batch_cipher where id=$1 for update", id)
		case "GET":
			if id == "" {
				e = v.loadSummaries(k, now)
			} else {
				e = v.load("select id,payload from batch_cipher where id=$1 and expires>$2", id, now)
			}
		case "maintenance":
			e = v.load("select id,payload from batch_cipher where lease_end<=$1 or expires<=$1 order by id limit 32 for update skip locked", now)
		case "boot":
			if _, e = tx.Exec(ctx, "select pg_advisory_xact_lock(7603,1)"); e != nil {
				return e
			}
			e = v.load("select id,payload from batch_cipher where project is null for update")
			if e == nil && len(v.all) == 0 {
				return v.load("select id,payload from batch_cipher limit 1")
			}
			if e != nil {
				return e
			}
			v.reindex = true
			for key, b := range v.all {
				if e = v.save(key, b); e != nil {
					return e
				}
			}
			return nil
		case "transfer":
			if _, e = tx.Exec(ctx, "select pg_advisory_xact_lock(7603,1)"); e != nil {
				return e
			}
			e = v.load("select id,payload from batch_cipher limit 1")
		default:
			e = v.load("select id,payload from batch_cipher where id=$1 for update", id)
		}
		if e != nil {
			return e
		}
		if e = fn(v); e != nil {
			return e
		}
		if op == "claim" && v.lastProject > 0 {
			_, e = tx.Exec(ctx, "update batch_lane set served=nextval('batch_turn') where project=$1", v.lastProject)
		}
		return e
	})
}

// 同一密钥、同一发布版本且尚未重投的死信才可恢复。未知出站结果永不自动放行。
func (q *jobs) replay(w http.ResponseWriter, r *http.Request, id string, k Key, route Route) {
	var in struct {
		Index   int
		Attempt string
	}
	if q.pool == nil || json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024)).Decode(&in) != nil || in.Index < 0 || in.Attempt == "" {
		fail(w, 400, "invalid_replay")
		return
	}
	status := 409
	var data any
	err := q.scoped("item", id, k, func(v *jobs) error {
		j, ok := v.all[id]
		if !ok || j.Owner.Project != k.Project || j.Owner.Key != k.ID {
			status = 404
			return nil
		}
		if j.Owner.Revision != route.Revision || in.Index >= len(j.Items) || time.Now().Unix() >= j.Created+int64(lifetime/time.Second) {
			return nil
		}
		item := j.Items[in.Index]
		if item.ID != in.Attempt || item.State != jobFailed || !item.Replay || !retryable(item.Error) {
			return nil
		}
		tag, e := v.tx.Exec(v.ctx, "update dead_letter set replayed=now() where batch_id=$1 and item=$2 and attempt=$3 and project=$4 and replayed is null", id, in.Index, item.ID, k.Project)
		if e != nil || tag.RowsAffected() != 1 {
			return e
		}
		j = j.copy()
		j.Items[in.Index] = itemResult{State: queued}
		status = 202
		data = j.result(id)
		return v.save(id, j)
	})
	if err != nil {
		fail(w, 503, errStorageUnavailable)
		return
	}
	if status != 202 {
		fail(w, status, "replay_denied")
		return
	}
	writeJSON(w, status, data)
}

func (q *jobs) decodeBatch(id string, data []byte) error {
	raw, e := q.box.Open(nil, nil, data, []byte(id))
	if e != nil {
		return e
	}
	var b batch
	if e = json.Unmarshal(raw, &b); e != nil {
		return e
	}
	q.all[id] = b
	return nil
}
