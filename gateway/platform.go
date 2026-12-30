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
	pilot                               *shadowModel
	Strong, Economy                     string
	Feedback                            map[string]float64
	Version, Gap, Prompt, Percent, Base int
	Cutoff                              float64
	Shadow                              bool
	Body, Previous, Evidence            string
	Scores                              map[string]float64
}

var lostDecisions atomic.Int64

func rollingSpare() bool { return os.Getenv("NEXUS_ROLLING_SPARE") == "1" }

func nodeName() string {
	if rollingSpare() {
		return "C"
	}
	if os.Getenv("NEXUS_SECONDARY") == "1" {
		return "B"
	}
	return "A"
}

// 路由证据由控制面按同一版本聚合，网关不直接查询评测或模板表。
func loadStrategies(s *Snapshot) error {
	var result map[int]strategy
	status := internal(fmt.Sprintf("strategies?version=%d", s.Version), nil, &result)
	if status != 200 || len(result) == 0 {
		return fmt.Errorf("策略获取失败 HTTP %d", status)
	}
	for p, v := range result {
		if p <= 0 || v.Version < 1 || v.Strong == "" || v.Economy == "" || v.Economy == v.Strong || (!v.Shadow && v.Evidence == "") {
			return fmt.Errorf("策略证据不完整")
		}
	}
	for _, r := range s.Routes {
		if r.Provider == "openai" && result[r.Project].Version == 0 {
			return fmt.Errorf("项目缺少策略")
		}
	}
	attachShadow(result)
	s.strategies = result
	return nil
}
func pulse(db *pgxpool.Pool) {
	defer db.Close()
	for {
		if s := current.Load(); s != nil && s.Until > time.Now().Unix() {
			ctx, cancel := context.WithTimeout(context.Background(), time.Second)
			refreshHeartbeats(ctx, db)
			// 临时副本只同步工作节点，不替 A、B 报告版本，也不遗留离线节点。
			if rollingSpare() {
				cancel()
				time.Sleep(2 * time.Second)
				continue
			}
			_, e := db.Exec(ctx, `insert into gateway_node values($1,$2,$3,$4,$5,now())
 on conflict(node) do update set version=excluded.version,workers=excluded.workers,queued=excluded.queued,backlog=excluded.backlog,seen=now() where gateway_node.version<=excluded.version`,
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
	{"SQL", regexp.MustCompile(`(?i)sql|\bwhere\b|select |join |count[(]|limit |索引|表.{0,50}查询|group by|having `)},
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
	Shadow                               string `json:",omitempty"`
	Category, Proposed, Reason, Evidence string
	Policy, Prompt                       int
}

// 高风险业务动作仅提升到已获准的强模型。缺少质量样本时仍按原来的无证据路径处理。
var consequential = regexp.MustCompile(`退款审批|发起退款|撤销付款|修改收件|取消订单|执行工作流|审批通过|跨表核对|多份凭证|冲突条款|核对账单`)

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
	// 旧版离线回放保留历史成对数据，线上策略从证据契约读取模型名。
	strong, economy := v.Strong, v.Economy
	if strong == "" && economy == "" {
		strong, economy = "gpt-4.1", "gpt-4.1-mini"
	}
	// 缺证据时不让自动路由将未覆盖的题型交给轻量候选。观察模式和固定路由保持原样。
	if _, ok := v.Scores[d.Category]; !ok {
		d.Reason = "no_evidence"
		if !v.Shadow && r.Baseline != 0 && r.Revision != r.Baseline && r.Model == economy && r.Stable == strong && r.BasePrice.Input > 0 {
			d.Proposed = r.Stable
			d.Reason = "baseline_unscored"
			return r.stableRoute(), d
		}
		return r, d
	}
	d.Evidence = v.Evidence
	d.Proposed = economy
	d.Reason = "economy"
	if gap, ok := v.Scores[d.Category]; ok && gap > float64(v.Gap) {
		d.Proposed = strong
		d.Reason = "quality"
	} else if len(c.Tools) > 0 || consequential.MatchString(c.Messages[len(c.Messages)-1].Content) {
		d.Proposed = strong
		d.Reason = "complex"
	} else if needsReasoning(c) {
		d.Proposed = strong
		d.Reason = "complex"
	}
	if r.Preference == "QUALITY" && d.Reason == "economy" {
		d.Proposed = strong
		d.Reason = "prefer_quality"
	}
	// 灰度外不给候选增量。只有已批准的双版本可实际换模。
	if r.Baseline == 0 || r.Baseline == r.Revision || v.Shadow {
		d.Reason = "shadow_" + d.Reason
		return r, d
	}
	base := r.stableRoute()
	if !((r.Model == strong && base.Model == economy) || (r.Model == economy && base.Model == strong)) {
		d.Reason = "unsupported_pair"
		return r, d
	}
	if r.Price.Input == 0 || base.Price.Input == 0 {
		d.Reason = "unpriced"
		return r, d
	}
	// 先按角色比较，再映射回版本。经济模型即使是稳定版也要接受相同的拥塞与延迟检查。
	if d.Reason == "economy" {
		cheap, full := r, base
		if base.Model == economy {
			cheap, full = base, r
		}
		a, b := latency(cheap, c.Stream), latency(full, c.Stream)
		cheapBusy, fullBusy := congested(cheap), congested(full)
		// 性能优化不能将请求改派到禁止的模型，也不改变质量优先和固定路由。
		available := full.permitsModel() && !(c.Stream && full.NoStream) && (full.ContextLimit <= 0 || amount(c.Messages)+c.Max <= full.ContextLimit)
		if available && !fullBusy {
			switch {
			case cheapBusy:
				d.Proposed, d.Reason = full.Model, "pressure"
			case r.Preference == "COST" && cheaperAtLimit(full.Price, cheap.Price, c):
				d.Proposed, d.Reason = full.Model, "price"
			case r.Preference == "LATENCY" && distinctLatency(a, b):
				if b < a {
					d.Proposed = full.Model
				}
				d.Reason = "prefer_latency"
			case r.Preference != "COST" && (cheap.Price.Input >= full.Price.Input || cheap.Price.Output > full.Price.Output):
				d.Proposed, d.Reason = full.Model, "price"
			case r.Preference != "COST" && a > 0 && b > 0 && a > 2*b+500:
				d.Proposed, d.Reason = full.Model, "latency"
			}
		}
	}
	if base.Model == d.Proposed {
		return base, d
	}
	return r, d
}

// 费用偏好下比较未享受前缀折扣时的输入与输出上限。仅在单价交叉时才需要分词。
func cheaperAtLimit(candidate, current Rate, c Chat) bool {
	if candidate.Input <= 0 || candidate.Output <= 0 || current.Input <= 0 || current.Output <= 0 || c.Max <= 0 {
		return false
	}
	if candidate.Input >= current.Input && candidate.Output >= current.Output {
		return false
	}
	if candidate.Input <= current.Input && candidate.Output <= current.Output {
		return true
	}
	n := amount(c.Messages)
	if n >= 1<<30 {
		return false
	}
	cost := func(rate Rate) int64 { return int64(n)*rate.Input + int64(c.Max)*rate.Output }
	return cost(candidate) < cost(current)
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
	if durableDecisions() {
		receipt := decisionReceipt{Version: 1, ID: rid, Project: k.Project, Revision: route.Revision, Model: route.Model, Node: nodeName(), Trace: trace, Decision: *d, Created: start.UTC(),
			Source: src, Saved: saved, Duration: time.Since(start).Milliseconds(), Status: status,
			Similarity: h.Get("X-Vector-Similarity"), Threshold: h.Get("X-Vector-Threshold"), Cluster: h.Get("X-Vector-Cluster"), Task: h.Get("X-Vector-Task"),
			Topic: h.Get("X-Topic-Group"), Phrase: h.Get("X-Phrase-Group"), Tokens: h.Get("X-Embedding-Tokens"), Quarantined: h.Get("X-Cache-Quarantine") == "1", Client: h.Get("X-Client-Tag")}
		if err := receipt.finish(); err != nil {
			lostDecisions.Add(1)
		}
		return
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

// 透传底层刷新失败，避免客户端断开后仍把流式请求记为成功。
func (w *trackedWriter) FlushError() error {
	return http.NewResponseController(w.ResponseWriter).Flush()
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
	b, _ := json.Marshal([]any{k, v.Version, d.Prompt, v.Cutoff, v.Feedback})
	return sha256.Sum256(b)
}
func bindNode(w http.ResponseWriter, s *Snapshot) {
	w.Header().Set("X-Nexus-Gateway", nodeName())
	w.Header().Set("X-Nexus-Policy", fmt.Sprint(s.Version))
}

// 仅在两侧都有足量近期样本、差异超过 50 毫秒且超过较快一方 10% 时响应延迟偏好。
func distinctLatency(a, b int64) bool {
	fast := min(a, b)
	return fast > 0 && max(a, b)-fast > max(50, fast/10)
}
