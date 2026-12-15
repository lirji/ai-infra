package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"time"
)

// 第三列为不可复用的近邻。按主题隔离校准和留出集，留出集不参与阈值搜索。
var calibration = [][3]string{
	{"什么是向量检索？", "向量检索是什么？", "什么是向量索引？"},
	{"什么是文本嵌入？", "文本嵌入的定义", "什么是图像嵌入？"},
	{"什么是缓存穿透？", "缓存穿透指什么？", "什么是缓存击穿？"},
	{"什么是读写分离？", "读写分离是什么？", "什么是存算分离？"},
	{"什么是注意力机制？", "注意力机制是什么意思？", "什么是多头注意力机制？"},
	{"什么是数据并行？", "数据并行的定义", "什么是模型并行？"},
	{"什么是模型蒸馏？", "模型蒸馏是什么？", "什么是模型量化？"},
	{"什么是请求合并？", "请求合并指什么？", "什么是请求重试？"},
	{"什么是连续批处理？", "连续批处理是什么？", "什么是动态批处理？"},
	{"什么是梯度累积？", "梯度累积的定义", "什么是梯度裁剪？"},
	{"什么是流水线并行？", "流水线并行是什么？", "什么是张量并行？"},
	{"什么是负载均衡器？", "负载均衡器是什么意思？", "什么是负载均衡算法？"},
}

type pairScore struct {
	positive, negative float64
	guard              bool
}
type evaluation struct{ Hits, FalseHits, RawFalseHits, Pairs int }

func scorePairs(rows []pairScore, t float64) evaluation {
	s := evaluation{Pairs: len(rows)}
	for _, r := range rows {
		if r.positive >= t {
			s.Hits++
		}
		if r.negative >= t {
			s.RawFalseHits++
			if r.guard {
				s.FalseHits++
			}
		}
	}
	return s
}
func tune(rows []pairScore) float64 {
	// 在允许的阈值内优先零误命中，再选召回最多的最高阈值。
	best := 1.
	hits := -1
	for i := 990; i >= 750; i-- {
		t := float64(i) / 1000
		s := scorePairs(rows, t)
		if s.FalseHits == 0 && s.Hits > hits {
			best = t
			hits = s.Hits
		}
	}
	return best
}
func calibrate() error {
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Second)
	defer cancel()
	v, e := vectorDB(ctx)
	if e != nil {
		return e
	}
	defer v.pool.Close()
	var inputs []string
	for _, x := range calibration {
		if vectorTopic(x[0]) == "" || vectorTopic(x[0]) != vectorTopic(x[1]) {
			return errors.New("校准集主题不一致")
		}
		inputs = append(inputs, x[:]...)
	}
	vec := make([]string, len(inputs))
	tokens := 0
	for i, text := range inputs {
		if v.pool.QueryRow(ctx, "select features::text from embedding_catalog where digest=$1", hashText(embeddingVersion+text)).Scan(&vec[i]) != nil {
			vec, tokens, e = v.embed(ctx, newRequestID(), 0, inputs)
			if e != nil {
				return e
			}
			break
		}
	}
	var rows []pairScore
	for i, x := range calibration {
		var s pairScore
		e = v.pool.QueryRow(ctx, "select 1-($1::vector <=> $2::vector),1-($1::vector <=> $3::vector)", vec[3*i], vec[3*i+1], vec[3*i+2]).Scan(&s.positive, &s.negative)
		if e != nil {
			return e
		}
		s.guard = vectorTopic(x[0]) == vectorTopic(x[2])
		rows = append(rows, s)
	}
	t := tune(rows[:8])
	train, test := scorePairs(rows[:8], t), scorePairs(rows[8:], t)
	report, _ := json.Marshal(map[string]any{"cutoff": t, "train": train, "holdout": test})
	fmt.Println(string(report), "new tokens", tokens)
	return pgx.BeginFunc(ctx, v.pool, func(tx pgx.Tx) error {
		for i, text := range inputs {
			if _, e := tx.Exec(ctx, "insert into embedding_catalog values($1,$2::vector) on conflict do nothing", hashText(embeddingVersion+text), vec[i]); e != nil {
				return e
			}
		}
		if test.FalseHits > 0 || test.Hits < 2 || train.Hits < 4 {
			fmt.Println("未通过校准门槛，保留原策略")
			return nil
		}
		_, err := tx.Exec(ctx, `insert into vector_policy(model,cutoff,report) values($1,$2,$3) on conflict(model) do update set cutoff=excluded.cutoff,report=excluded.report,calibrated=now()`, embeddingVersion, t, report)
		return err
	})
}
