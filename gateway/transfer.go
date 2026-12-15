package main

import (
	"encoding/json"
	"errors"
	bolt "go.etcd.io/bbolt"
	"log"
	"os"
	"time"
)

// 仅在本机旧实例下线后读原库。导入标记和密文同事务提交，源库原样保留。
func transfer() error {
	secret := os.Getenv("CONTROL_SERVICE_TOKEN")
	q, e := sharedJobs("nexus", secret)
	if e != nil {
		return e
	}
	defer q.pool.Close()
	path := ".local/events/batches.db"
	if _, e = os.Stat(path); os.IsNotExist(e) {
		return nil
	}
	db, e := bolt.Open(path, 0600, &bolt.Options{ReadOnly: true, Timeout: time.Second})
	if e != nil {
		return e
	}
	defer db.Close()
	return q.scoped("transfer", "", Key{}, func(v *jobs) error {
		tag, e := v.tx.Exec(v.ctx, "insert into batch_import(source) values('local-v1') on conflict do nothing")
		if e != nil || tag.RowsAffected() == 0 {
			return e
		}
		if len(v.all) > 0 {
			return errors.New("目标已有批次，拒绝覆盖")
		}
		return db.View(func(t *bolt.Tx) error {
			b := t.Bucket(jobBucket)
			if b == nil {
				return errors.New("缺少原批次表")
			}
			e := b.ForEach(func(k, val []byte) error {
				raw, e := v.box.Open(nil, nil, val, k)
				if e != nil {
					return e
				}
				var j batch
				if e = json.Unmarshal(raw, &j); e != nil {
					return e
				}
				for _, item := range j.Items {
					if item.State == running || item.State == queued || item.State == leased {
						return errors.New("仍有未结束批次，先排空")
					}
				}
				return v.save(string(k), j)
			})
			if e == nil {
				log.Printf("读取 %d 个已结束批次", len(v.all))
			}
			return e
		})
	})
}
