package main

import (
	"context"
	"encoding/json"
	"errors"
	"github.com/jackc/pgx/v5"
	"os"
	"testing"
	"time"
)

// 同主题跨意图作硬负例。滚动部署期间各网关只读已经通过留出的阈值。
func TestTaskCalibration(t *testing.T) {
	if os.Getenv("NEXUS_TASK_CALIBRATION") != "run" {
		t.Skip("显式执行真实嵌入校准")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 50*time.Second)
	defer cancel()
	v, e := vectorDB(ctx)
	if e != nil {
		t.Fatal(e)
	}
	defer v.pool.Close()
	topics := []string{"负载均衡", "向量检索", "请求合并", "事务隔离", "限流器", "分布式锁", "一致性哈希", "消息队列", "增量备份", "令牌桶", "任务调度", "数据分片", "读写分离", "链路追踪", "请求路由", "垃圾回收", "数据压缩", "一致性快照", "索引下推", "服务注册", "分库分表", "断路器", "慢查询日志", "缓存预热", "多版本并发控制", "事务日志", "数据脱敏", "存储过程", "进程调度", "故障转移", "反向代理", "身份认证"}
	var inputs []string
	for _, name := range topics {
		for _, suffix := range []string{"有什么用途？", "有什么用？", "的原理是什么？", "如何工作？"} {
			q := name + suffix
			_, topic, _ := taskScope(q)
			if topic != name {
				t.Fatal(q)
			}
			inputs = append(inputs, q)
		}
	}
	vec := map[string]string{}
	var missing []string
	for _, q := range inputs {
		var f string
		e = v.pool.QueryRow(ctx, "select features::text from embedding_catalog where digest=$1", hashText(embeddingVersion+q)).Scan(&f)
		if errors.Is(e, pgx.ErrNoRows) {
			missing = append(missing, q)
			continue
		}
		if e != nil {
			t.Fatal(e)
		}
		vec[q] = f
	}
	for len(missing) > 0 {
		batch := missing[:min(len(missing), 16)]
		missing = missing[len(batch):]
		features, n, e := v.embed(ctx, newRequestID(), 0, batch)
		if e != nil {
			t.Fatal(e)
		}
		t.Log("tokens", n)
		for i, q := range batch {
			vec[q] = features[i]
			if _, e = v.pool.Exec(ctx, "insert into embedding_catalog values($1,$2) on conflict do nothing", hashText(embeddingVersion+q), features[i]); e != nil {
				t.Fatal(e)
			}
		}
	}
	out := map[string]any{}
	for i, task := range []string{"purpose", "mechanism"} {
		var rows []pairScore
		for n := range topics {
			a, b, c := inputs[n*4+2*i], inputs[n*4+2*i+1], inputs[n*4+2*(1-i)]
			ta, _, _ := taskScope(a)
			tb, _, _ := taskScope(b)
			tc, _, _ := taskScope(c)
			if ta != task || tb != task || tc == task {
				t.Fatal("意图不匹配")
			}
			r := pairScore{guard: ta == tc}
			e = v.pool.QueryRow(ctx, "select 1-($1::vector <=> $2::vector),1-($1::vector <=> $3::vector)", vec[a], vec[b], vec[c]).Scan(&r.positive, &r.negative)
			if e != nil {
				t.Fatal(e)
			}
			rows = append(rows, r)
		}
		threshold := tune(rows[:16])
		if task == "purpose" {
			threshold = max(threshold, .95)
		} else {
			threshold = max(threshold, .844)
		}
		valid := scorePairs(rows[16:], threshold)
		report := map[string]any{"cutoff": threshold, "train": scorePairs(rows[:16], threshold), "holdout": valid}
		report["accepted"] = valid.FalseHits == 0 && valid.Hits >= 12
		out[task] = report
		data, _ := json.Marshal(report)
		if valid.FalseHits == 0 && valid.Hits >= 12 {
			_, e = v.pool.Exec(ctx, "insert into vector_policy(model,cutoff,report) values($1,$2,$3) on conflict(model) do update set cutoff=excluded.cutoff,report=excluded.report,calibrated=now()", embeddingVersion+"/"+task, threshold, data)
			if e != nil {
				t.Fatal(e)
			}
		}
		t.Log(task, threshold, valid)
	}
	raw, _ := json.MarshalIndent(out, "", "  ")
	if e = os.WriteFile("../docs/results/task-calibration.json", append(raw, '\n'), 0644); e != nil {
		t.Fatal(e)
	}
}
