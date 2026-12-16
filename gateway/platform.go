package main

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

var platform *pgxpool.Pool

type strategy struct {
	Feedback                            map[string]float64
	Version, Gap, Prompt, Percent, Base int
	Cutoff                              float64
	Shadow                              bool
	Body, Previous, Evidence            string
	Scores                              map[string]float64
}

var lostDecisions atomic.Int64

func nodeName() string {
	if os.Getenv("NEXUS_SECONDARY") == "1" {
		return "B"
	}
	return "A"
}

// 网关只读取已发布配置。项目策略与最新一次完整评测一起作为决策快照。
func loadStrategies(s *Snapshot) error {
	// 聚合查询遇到短暂排队时避免每秒销毁连接，发布前仍检查控制面的原始有效期。
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	rows, e := platform.Query(ctx, `select p.project,p.version,p.gap,p.cutoff,
 p.shadow or not coalesce(e.ready and p.approved_run=e.run,false),
 coalesce(t.version,0),coalesce(t.body,''),coalesce(t.percent,0),coalesce(b.version,0),coalesce(b.body,''),
 coalesce(e.scores,'{}'::jsonb),case when e.ready then e.run::text else '' end,
 coalesce((select jsonb_object_agg(task,floor) from (
 select cache_task task,max(similarity)+0.001 as floor from decision_log
 where project=p.project and cache_task is not null and rejected_by is not null and similarity is not null
 and created>now()-interval '30 days' group by cache_task) recent),'{}'::jsonb)
 from routing_policy p left join route_evidence e on e.project=p.project left join lateral(select * from prompt_revision where project=p.project order by version desc limit 1)t on true
 left join prompt_revision b on b.project=p.project and b.version=t.baseline where (select version from policy)=$1`, s.Version)
	if e != nil {
		return e
	}
	defer rows.Close()
	result := map[int]strategy{}
	for rows.Next() {
		var p int
		var v strategy
		if e = rows.Scan(&p, &v.Version, &v.Gap, &v.Cutoff, &v.Shadow, &v.Prompt, &v.Body, &v.Percent, &v.Base, &v.Previous, &v.Scores, &v.Evidence, &v.Feedback); e != nil {
			return e
		}
		result[p] = v
	}
	if e = rows.Err(); e != nil {
		return e
	}
	if len(result) == 0 {
		return fmt.Errorf("控制面版本已更新")
	}
	s.strategies = result
	return nil
}
func pulse(db *pgxpool.Pool) {
	defer db.Close()
	for {
		if s := current.Load(); s != nil && s.Until > time.Now().Unix() {
			ctx, cancel := context.WithTimeout(context.Background(), time.Second)
			refreshHeartbeats(ctx, db)
			_, e := db.Exec(ctx, `insert into gateway_node values($1,$2,$3,$4,$5,now())
 on conflict(node) do update set version=excluded.version,workers=excluded.workers,queued=excluded.queued,backlog=excluded.backlog,seen=now()`,
				nodeName(), s.Version, onlineWorkers(), batchQueued.Load(), backlog.Load())
			if e != nil {
				storeErrors.Add(1)
			}
			cancel()
		}
		time.Sleep(2 * time.Second)
	}
}

var categories = []struct {
	name    string
	pattern *regexp.Regexp
}{
	{"分布式", regexp.MustCompile("(?i)分布式|共识|副本|仲裁|kafka|选举|节点|任务均分|raft")},
	{"SQL", regexp.MustCompile("(?i)sql|\bwhere\b|select |join |count[(]|limit |索引|表.{0,50}查询|group by|having ")},
	{"Java", regexp.MustCompile("(?i)java|jvm|spring|intstream")},
	{"摘要", regexp.MustCompile("总结|摘要|概括|归纳")},
	{"信息提取", regexp.MustCompile("提取|抽取")},
	{"业务场景", regexp.MustCompile("订单|库存|工单|应付|出货|仓库")},
	{"数学逻辑", regexp.MustCompile("[×÷=]|推导|组合|倍数|整除|概率")},
}

func classify(c Chat) string {
	if len(c.Messages) == 1 && len(c.Messages[0].Content) > 8192 {
		return "长上下文"
	}
	if len(c.Messages) > 1 {
		return "多轮"
	}
	for _, v := range categories {
		if v.pattern.MatchString(c.Messages[0].Content) {
			return v.name
		}
	}
	return "日常问答"
}
func (v strategy) template(key string) (int, string) {
	bucket := sha256.Sum256([]byte("prompt/" + key))
	if int(binary.BigEndian.Uint32(bucket[:4])%100) < v.Percent {
		return v.Prompt, v.Body
	}
	return v.Base, v.Previous
}

type decision struct {
	Category, Proposed, Reason, Evidence string
	Policy, Prompt                       int
}

func plan(v strategy, r Route, c Chat, auto bool) (Route, decision) {
	d := decision{Category: classify(c), Policy: v.Version, Proposed: r.Model, Reason: "fixed"}
	if !auto {
		return r, d
	}
	if r.Provider != "openai" || (v.Version == 0 && !openAIWorkspace()) {
		out, reason := choose(r, c)
		d.Reason = reason
		d.Proposed = out.Model
		return out, d
	}
	// 缺证据时不让自动路由将未覆盖的题型交给轻量候选。观察模式和固定路由保持原样。
	if _, ok := v.Scores[d.Category]; !ok {
		d.Reason = "no_evidence"
		if !v.Shadow && r.Baseline != 0 && r.Revision != r.Baseline && r.Model == "gpt-4.1-mini" && r.Stable == "gpt-4.1" && r.BasePrice.Input > 0 {
			d.Proposed = r.Stable
			d.Reason = "baseline_unscored"
			return r.stableRoute(), d
		}
		return r, d
	}
	d.Evidence = v.Evidence
	d.Proposed = "gpt-4.1-mini"
	d.Reason = "economy"
	if gap, ok := v.Scores[d.Category]; ok && gap > float64(v.Gap) {
		d.Proposed = "gpt-4.1"
		d.Reason = "quality"
	} else if needsReasoning(c) {
		d.Proposed = "gpt-4.1"
		d.Reason = "complex"
	}
	if r.Preference == "QUALITY" && d.Reason == "economy" {
		d.Proposed = "gpt-4.1"
		d.Reason = "prefer_quality"
	}
	// 灰度外不给候选增量。只有已批准的双版本可实际换模。
	if r.Baseline == 0 || r.Baseline == r.Revision || v.Shadow {
		d.Reason = "shadow_" + d.Reason
		return r, d
	}
	base := r.stableRoute()
	if !((r.Model == "gpt-4.1" && base.Model == "gpt-4.1-mini") || (r.Model == "gpt-4.1-mini" && base.Model == "gpt-4.1")) {
		d.Reason = "unsupported_pair"
		return r, d
	}
	if r.Price.Input == 0 || base.Price.Input == 0 {
		d.Reason = "unpriced"
		return r, d
	}
	// 只有经济型提案可因负载退回强模型，保护复杂任务，禁止越过灰度桶。
	if r.Preference == "LATENCY" && d.Reason == "economy" {
		a, b := latency(r, c.Stream), latency(base, c.Stream)
		if a > 0 && b > 0 && a != b {
			d.Proposed = r.Model
			if b < a {
				d.Proposed = base.Model
			}
			d.Reason = "prefer_latency"
		}
	}
	if d.Reason == "economy" && d.Proposed == base.Model && (base.Price.Input >= r.Price.Input || base.Price.Output > r.Price.Output) {
		d.Proposed = r.Model
		d.Reason = "price"
	}
	if d.Reason == "economy" && d.Proposed == r.Model {
		a, b := latency(r, c.Stream), latency(base, c.Stream)
		switch {
		case r.Price.Input >= base.Price.Input || r.Price.Output > base.Price.Output:
			d.Proposed = base.Model
			d.Reason = "price"
		case congested(r) && !congested(base):
			d.Proposed = base.Model
			d.Reason = "pressure"
		case r.Preference != "COST" && a > 0 && b > 0 && a > 2*b+500:
			d.Proposed = base.Model
			d.Reason = "latency"
		}
	}
	if base.Model == d.Proposed {
		return base, d
	}
	return r, d
}
func recordDecision(w http.ResponseWriter, rid, trace string, k Key, route Route, d *decision, start time.Time) {
	if platform == nil {
		return
	}
	h := w.Header()
	src := h.Get("X-Cache-Source")
	if h.Get("X-Nexus-Cache") != "hit" {
		src = "generation"
	}
	saved, _ := strconv.ParseInt(h.Get("X-Saved-Nanousd"), 10, 64)
	status := 200
	if a, ok := w.(*trackedWriter); ok {
		status = a.status
	}
	if status >= 400 {
		src = "rejected"
		saved = 0
	}
	ctx, cancel := context.WithTimeout(context.Background(), 300*time.Millisecond)
	defer cancel()
	_, e := platform.Exec(ctx, `insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace,evidence_run,similarity,threshold,topic_hash,cache_task,cluster_id,phrase_id,embedding_tokens,quarantined,client_tag)
 values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,nullif($15,'')::uuid,nullif($16,'')::float8,nullif($17,'')::float8,nullif($18,''),nullif($19,''),nullif($20,''),nullif($21,''),nullif($22,'')::int,$23,nullif($24,'')) on conflict do nothing`, rid, k.Project, nodeName(), route.Model, d.Category, d.Proposed, d.Reason, src, saved, time.Since(start).Milliseconds(), d.Policy, d.Prompt, status, trace, d.Evidence, h.Get("X-Vector-Similarity"), h.Get("X-Vector-Threshold"), h.Get("X-Vector-Cluster"), h.Get("X-Vector-Task"), h.Get("X-Topic-Group"), h.Get("X-Phrase-Group"), h.Get("X-Embedding-Tokens"), h.Get("X-Cache-Quarantine") == "1", h.Get("X-Client-Tag"))
	if e != nil {
		lostDecisions.Add(1)
	}
}

type trackedWriter struct {
	http.ResponseWriter
	status int
}

func (w *trackedWriter) WriteHeader(status int) {
	w.status = status
	w.ResponseWriter.WriteHeader(status)
}
func (w *trackedWriter) Flush() {
	if f, ok := w.ResponseWriter.(http.Flusher); ok {
		f.Flush()
	}
}
func (w *trackedWriter) Unwrap() http.ResponseWriter { return w.ResponseWriter }

// 只处理显式选择的模板。客户端原始消息不落决策日志。
func applyPrompt(c *Chat, v strategy, k Key, d *decision) bool {
	version, body := v.template(k.ID)
	if version == 0 || strings.TrimSpace(body) == "" {
		return false
	}
	d.Prompt = version
	c.Messages = append([]Message{{Role: "system", Content: body}}, c.Messages...)
	return len(c.Messages) <= 32 && withinInputLimit(*c)
}
func keyVersion(v strategy, d decision, k cacheKey) cacheKey {
	b, _ := json.Marshal([]any{k, v.Version, d.Prompt})
	return sha256.Sum256(b)
}
func bindNode(w http.ResponseWriter, s *Snapshot) {
	w.Header().Set("X-Nexus-Gateway", nodeName())
	w.Header().Set("X-Nexus-Policy", fmt.Sprint(s.Version))
}
