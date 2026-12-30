package main

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// 只保留原 decision_log 的元数据。草稿不推断终态，重放没有推理或计量入口。
type decisionReceipt struct {
	Version, Project, Revision                                          int
	ID, Node, Model, Trace                                              string
	Decision                                                            decision
	Source                                                              string
	Saved, Duration                                                     int64
	Status                                                              int
	Similarity, Threshold, Cluster, Task, Topic, Phrase, Tokens, Client string
	Quarantined                                                         bool
	Created                                                             time.Time
}

var decisionPending, decisionGaps, decisionConflicts atomic.Int64
var decisionLock sync.Mutex

func decisionDir() string    { return filepath.Join(dir, "decisions") }
func durableDecisions() bool { return os.Getenv("NEXUS_DECISION_RECEIPTS") == "1" }

func (v decisionReceipt) path() string { return filepath.Join(decisionDir(), hashText(v.ID)) }

// 文件先同步再原子更名，目录同步完成才允许继续。
func (v decisionReceipt) persist(ext string) error {
	data, err := json.Marshal(v)
	if err != nil || len(data) > 12<<10 {
		return errors.New("invalid decision receipt")
	}
	f, err := os.CreateTemp(decisionDir(), ".stage-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if _, err = f.Write(data); err == nil {
		err = f.Sync()
	}
	if e := f.Close(); err == nil {
		err = e
	}
	if err != nil {
		return err
	}
	if err = os.Rename(f.Name(), v.path()+ext); err != nil {
		return err
	}
	return syncDecisionDir()
}

func syncDecisionDir() error {
	d, err := os.Open(decisionDir())
	if err != nil {
		return err
	}
	defer d.Close()
	return d.Sync()
}

func (v decisionReceipt) begin() error {
	decisionLock.Lock()
	defer decisionLock.Unlock()
	if decisionPending.Load()+decisionGaps.Load()+decisionConflicts.Load() >= 10000 {
		return errors.New("decision backlog")
	}
	for _, ext := range []string{".draft", ".ready", ".conflict"} {
		if _, err := os.Lstat(v.path() + ext); !os.IsNotExist(err) {
			return errors.New("decision already exists")
		}
	}
	if err := v.persist(".draft"); err != nil {
		return err
	}
	decisionGaps.Add(1)
	return nil
}

func (v decisionReceipt) finish() error {
	decisionLock.Lock()
	defer decisionLock.Unlock()
	if v.Status < 100 || v.Status > 599 {
		return errors.New("decision missing status")
	}
	if err := v.persist(".ready"); err != nil {
		return err
	}
	decisionPending.Add(1)
	if err := os.Remove(v.path() + ".draft"); err != nil {
		return err
	}
	decisionGaps.Add(-1)
	return syncDecisionDir()
}

// 复用现有受信网关到平台库的连接，重复请求只比对摘要，不修改原始发生时间。
func (v decisionReceipt) deliver(db *pgxpool.Pool) (bool, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 300*time.Millisecond)
	defer cancel()
	data, err := json.Marshal(v)
	if err != nil {
		return false, err
	}
	digest := hashText(string(data))
	d := v.Decision
	tag, err := db.Exec(ctx, `insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace,evidence_run,similarity,threshold,topic_hash,cache_task,cluster_id,phrase_id,embedding_tokens,quarantined,client_tag,created,receipt_digest,route_revision,receipt_version,shadow_observation)
 values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,nullif($15,'')::uuid,nullif($16,'')::float8,nullif($17,'')::float8,nullif($18,''),nullif($19,''),nullif($20,''),nullif($21,''),nullif($22,'')::int,$23,nullif($24,''),$25,$26,$27,$28,nullif($29,'')::jsonb) on conflict(id) do nothing`,
		v.ID, v.Project, v.Node, v.Model, d.Category, d.Proposed, d.Reason, v.Source, v.Saved, v.Duration, d.Policy, d.Prompt, v.Status, v.Trace, d.Evidence, v.Similarity, v.Threshold, v.Cluster, v.Task, v.Topic, v.Phrase, v.Tokens, v.Quarantined, v.Client, v.Created, digest, v.Revision, v.Version, d.Shadow)
	if err != nil || tag.RowsAffected() == 1 {
		return false, err
	}
	var same bool
	err = db.QueryRow(ctx, "select coalesce(receipt_digest=$2,false) from decision_log where id=$1", v.ID, digest).Scan(&same)
	return !same, err
}

func readDecision(path string) (decisionReceipt, error) {
	var v decisionReceipt
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Size() > 12<<10 {
		return v, errors.New("invalid decision file")
	}
	raw, err := os.ReadFile(path)
	if err != nil || json.Unmarshal(raw, &v) != nil || v.Version != 1 || v.Project <= 0 || v.Revision <= 0 || v.Created.IsZero() || v.Status < 100 || v.Status > 599 || v.path()+".ready" != path {
		return v, errors.New("invalid decision")
	}
	return v, nil
}

// 启动盘点不删除孤立草稿，交由人工查证。
func recoverDecisions() error {
	if err := os.MkdirAll(decisionDir(), 0700); err != nil {
		return err
	}
	files, err := os.ReadDir(decisionDir())
	if err != nil {
		return err
	}
	for _, f := range files {
		switch filepath.Ext(f.Name()) {
		case ".ready":
			decisionPending.Add(1)
		case ".draft":
			decisionGaps.Add(1)
		case ".conflict":
			decisionConflicts.Add(1)
		default:
			if strings.HasPrefix(f.Name(), ".stage-") {
				decisionGaps.Add(1)
			}
		}
	}
	return nil
}

func retryDecisions(ctx context.Context, db *pgxpool.Pool) {
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	offset := 0
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
		if decisionPending.Load() == 0 {
			continue
		}
		files, err := os.ReadDir(decisionDir())
		if err != nil {
			lostDecisions.Add(1)
			continue
		}
		remaining := 64
		for i := 0; i < len(files) && remaining > 0; i++ {
			f := files[offset%len(files)]
			offset++
			if filepath.Ext(f.Name()) != ".ready" {
				continue
			}
			remaining--
			path := filepath.Join(decisionDir(), f.Name())
			v, err := readDecision(path)
			conflict := err != nil
			if !conflict {
				conflict, err = v.deliver(db)
				if err != nil {
					continue
				}
			}
			decisionLock.Lock()
			if conflict {
				err = os.Rename(path, strings.TrimSuffix(path, ".ready")+".conflict")
				if err == nil {
					decisionConflicts.Add(1)
					lostDecisions.Add(1)
				}
			} else {
				err = os.Remove(path)
			}
			if err == nil {
				decisionPending.Add(-1)
				err = syncDecisionDir()
			}
			if err != nil {
				lostDecisions.Add(1)
			}
			decisionLock.Unlock()
		}
	}
}
