package main

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"slices"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

// 由管理端按项目下发。权重为零的槽位不接收新流量。
type Rules struct {
	Tenant                               string
	Project, A, B, C, RPM, TPM, Parallel int
	Strategy                             string
	Strict                               bool
	Generation                           int64
}

func (s *Snapshot) rules(p int) Rules {
	if i, ok := s.byRule[p]; ok {
		return s.Rules[i]
	}
	return Rules{Project: p, A: 1, B: 1, C: 1, Strategy: "round"}
}

type Node struct {
	Circuit  string  `json:"circuit"`
	Latency  float64 `json:"latency_ms"`
	Failures int     `json:"failures"`
	ID       int     `json:"id"`
	Healthy  bool    `json:"healthy"`
	Active   int     `json:"active"`
	Calls    uint64  `json:"calls"`
}
type affinity struct {
	index int
	until time.Time
}
type Pool struct {
	sync.Mutex
	nodes    [3]Node
	breakers [3]breaker
	cursors  map[int][3]int
	cache    map[[32]byte]affinity
}

var pool = newPool()

func newPool() *Pool {
	p := &Pool{cursors: make(map[int][3]int), cache: make(map[[32]byte]affinity)}
	for i := range p.nodes {
		p.nodes[i].ID = i + 1
	}
	return p
}

var urls = [3]string{mockURL, "http://127.0.0.1:19107/v1/chat/completions", "http://127.0.0.1:19108/v1/chat/completions"}

func (p *Pool) view() [3]Node {
	p.Lock()
	defer p.Unlock()
	nodes := p.nodes
	for i := range nodes {
		nodes[i].Circuit = p.breakers[i].state(time.Now())
		nodes[i].Failures = p.breakers[i].failures
	}
	return nodes
}
func (p *Pool) health(i int, h bool) { p.Lock(); p.nodes[i].Healthy = h; p.Unlock() }
func probe(i int) {
	client := http.Client{Timeout: 500 * time.Millisecond, CheckRedirect: noRedirect}
	for {
		resp, err := client.Get(urls[i])
		ok := err == nil && resp.StatusCode == 200
		if err == nil {
			resp.Body.Close()
		}
		pool.health(i, ok)
		time.Sleep(650 * time.Millisecond)
	}
}

// 平滑加权轮询打破同负载平局。亲和只用项目内短期摘要，远端排队时主动放弃。
func (p *Pool) pick(r Rules, c Chat) (int, func(bool)) {
	i, end := p.selectNode(r, c)
	if i < 0 {
		return -1, nil
	}
	return i, func(ok bool) {
		if ok {
			end(healthy)
		} else {
			end(fault)
		}
	}
}

// 自适应得分结合平滑响应耗时、权重和在途量，未采样实例使用统一先验。
func (p *Pool) selectNode(r Rules, c Chat) (int, func(result)) {
	p.Lock()
	defer p.Unlock()
	now := time.Now()
	weights := [3]int{r.A, r.B, r.C}
	score := p.cursors[r.Project]
	best, total := -1, 0
	for i, n := range p.nodes {
		w := weights[i]
		if !n.Healthy || w <= 0 || !p.breakers[i].ready(now) {
			weights[i] = 0
			score[i] = 0
			continue
		}
		score[i] += w
		total += w
		if best < 0 || score[i] > score[best] {
			best = i
		}
	}
	if best < 0 {
		return -1, nil
	}
	score[best] -= total
	p.cursors[r.Project] = score
	if r.Strategy == "adaptive" {
		cost := func(i int) float64 {
			n := p.nodes[i]
			latency := n.Latency
			if latency == 0 {
				latency = 10
			}
			return float64(n.Active+1) * max(1, latency) / float64(weights[i])
		}
		// 每个副本定期获得一个观测机会，避免一次慢请求永久饿死。
		if (p.nodes[0].Calls+p.nodes[1].Calls+p.nodes[2].Calls)%10 != 0 {
			for i, w := range weights {
				if w > 0 && cost(i) < cost(best) {
					best = i
				}
			}
		}
	} else if r.Strategy != "round" {
		for i, n := range p.nodes {
			if n.Healthy && weights[i] > 0 && n.Active*weights[best] < p.nodes[best].Active*weights[i] {
				best = i
			}
		}
	}
	var digest [32]byte
	if r.Strategy == "prefix" {
		text := c.Messages[0].Content
		if len(text) > 128 {
			text = text[:128]
		}
		digest = sha256.Sum256([]byte(fmt.Sprintf("%d/%s/%s/%s", r.Project, c.Model, c.Messages[0].Role, text)))
		if hit, found := p.cache[digest]; found && time.Now().Before(hit.until) {
			n := p.nodes[hit.index]
			if weights[hit.index] > 0 && n.Healthy && n.Active <= p.nodes[best].Active {
				best = hit.index
			}
		}
	}
	p.nodes[best].Active++
	p.nodes[best].Calls++
	epoch := p.breakers[best].begin()
	return best, func(outcome result) {
		p.Lock()
		defer p.Unlock()
		p.nodes[best].Active--
		p.breakers[best].complete(epoch, outcome, time.Now())
		if outcome == healthy {
			elapsed := float64(time.Since(now).Microseconds()) / 1000
			n := &p.nodes[best]
			if n.Latency == 0 {
				n.Latency = elapsed
			} else {
				n.Latency = 0.8*n.Latency + 0.2*elapsed
			}
		}
		if outcome == healthy && r.Strategy == "prefix" {
			// 满容量时只替换一个样本中最早到期的键，刷新热键不触发淘汰。
			if _, found := p.cache[digest]; !found && len(p.cache) >= 1024 {
				var victim [32]byte
				var earliest time.Time
				count := 0
				for k, item := range p.cache {
					if count == 0 || item.until.Before(earliest) {
						victim, earliest = k, item.until
					}
					count++
					if count == 16 {
						break
					}
				}
				delete(p.cache, victim)
			}
			p.cache[digest] = affinity{best, time.Now().Add(time.Minute)}
		}
	}
}

// 共享准入先按消息字节上界和输出预算预留。模拟引擎输入固定为 8。
func reserve(r Rules, c Chat, route Route, id, parent, owner string) int {
	if !r.Strict && route.Provider != "openai" {
		return 200
	}
	if route.Provider == "openai" && r.Generation == 0 {
		return 503
	}
	budget := c.Max + 8
	if c.Task != nil {
		budget += len(c.Task.body)
	} else if route.Provider != "mock" {
		for _, m := range c.Messages {
			budget += len(m.Content) + 16
		}
	}
	b, _ := json.Marshal(map[string]any{"key": owner, "project": r.Project, "id": id, "budget": budget, "generation": r.Generation, "revision": route.Revision, "output": c.Max})
	return internal("reserve", b, nil, parent)
}

// 有界项目轮转等待队列。等待者由单个互斥区授予名额，超时和取消只归还一次。
type ticket struct {
	long    bool
	since   time.Time
	tenant  string
	batch   bool
	project int
	ready   chan struct{}
}
type scheduler struct {
	projects   map[int]int
	tenants    map[string]int
	shortRun   int
	lastTenant string
	sync.Mutex
	active, last, interactive int
	background                int
	limit, pressure, stable   int
	pending                   []*ticket
}

var gate scheduler

// 后台只占用交互保留量之外的名额。等待期也占后台额度，防止排队挤满交互队列。
// 配置缺省沿用旧调度。无效值只暂停后台，不影响前台及已在途的请求。
func (g *scheduler) admitReserved(ctx context.Context, r Rules, c Chat) func() {
	_, internal := ctx.Value(ownerContext{}).(ticketOwner)
	raw := os.Getenv("NEXUS_INTERACTIVE_RESERVE")
	if raw == "" || !(internal || backgroundProject(r.Project)) {
		if !g.admit(ctx, r, c) {
			return nil
		}
		return func() { g.leave(r) }
	}
	reserve, err := strconv.Atoi(raw)
	g.Lock()
	if err != nil || reserve < 1 || reserve >= g.capacityLocked() || g.background >= g.capacityLocked()-reserve {
		g.Unlock()
		projectQueueRejected.Add(1)
		return nil
	}
	g.background++
	g.Unlock()
	release := func() {
		g.Lock()
		g.background--
		g.Unlock()
	}
	if !g.admit(ctx, r, c) {
		release()
		return nil
	}
	// 等待期间可能收缩。只拒绝尚未派发的请求，原在途请求自然排空。
	g.Lock()
	over := g.background > g.capacityLocked()-reserve
	g.Unlock()
	leave := func() { g.leave(r); release() }
	if over {
		leave()
		projectQueueRejected.Add(1)
		return nil
	}
	return leave
}

// 只为已拿到全局名额的请求计数。压力收缩时给其他租户保留最后一席。
func (g *scheduler) admit(ctx context.Context, r Rules, c Chat) bool {
	size := 0
	for _, m := range c.Messages {
		size += len(m.Content)
	}
	if !g.enterClass(ctx, r.Project, r.Tenant, size > 4096 || c.Max > 512 || c.Task != nil) {
		return false
	}
	g.Lock()
	if (r.Strict && r.Parallel > 0 && g.projects[r.Project] >= r.Parallel) ||
		(r.Tenant != "" && g.capacityLocked() < maxSlots && g.tenants[r.Tenant] >= g.capacityLocked()-1) {
		g.Unlock()
		projectQueueRejected.Add(1)
		g.release()
		return false
	}
	if g.projects == nil {
		g.projects = make(map[int]int)
		g.tenants = make(map[string]int)
	}
	g.projects[r.Project]++
	g.tenants[r.Tenant]++
	g.Unlock()
	return true
}
func (g *scheduler) leave(r Rules) {
	g.Lock()
	g.projects[r.Project]--
	g.tenants[r.Tenant]--
	if g.projects[r.Project] == 0 {
		delete(g.projects, r.Project)
	}
	if g.tenants[r.Tenant] == 0 {
		delete(g.tenants, r.Tenant)
	}
	g.releaseLocked()
	g.Unlock()
}
func (g *scheduler) release() {
	g.Lock()
	defer g.Unlock()
	g.releaseLocked()
}
func (g *scheduler) releaseLocked() {
	g.active--
	if g.active < g.capacityLocked() && len(g.pending) > 0 {
		g.wakeLocked()
	}
}

// 释放与扩容共用一个公平交接路径。调用方持锁并确认存在空位和等待者。
func (g *scheduler) wakeLocked() {
	g.active++
	// 先按服务端租户轮转，再选择项目。旧快照的空租户仍按项目轮转。
	tenant := g.pending[0].tenant
	for _, t := range g.pending {
		if t.tenant != g.lastTenant {
			tenant = t.tenant
			break
		}
	}
	project := -1
	for _, t := range g.pending {
		if t.tenant != tenant {
			continue
		}
		project = t.project
		if t.project != g.last {
			project = t.project
			break
		}
	}
	chosen := -1
	for i, t := range g.pending {
		if t.project != project || t.tenant != tenant {
			continue
		}
		if chosen < 0 {
			chosen = i
		}
		if t.batch == (g.interactive >= 3) {
			chosen = i
			break
		}
	}
	// 只在同一租户、项目和交互类别内优先短请求。队首等待过半或连续三个短请求后按原顺序交接。
	first := g.pending[chosen]
	if first.long && g.shortRun < 3 && time.Since(first.since) < 60*time.Millisecond {
		for i := chosen + 1; i < len(g.pending); i++ {
			q := g.pending[i]
			if q.tenant == tenant && q.project == project && q.batch == first.batch && !q.long {
				chosen = i
				break
			}
		}
	}
	t := g.pending[chosen]
	if t.long {
		g.shortRun = 0
	} else {
		g.shortRun = min(3, g.shortRun+1)
	}
	if t.batch {
		g.interactive = 0
	} else {
		g.interactive = min(3, g.interactive+1)
	}
	g.pending = slices.Delete(g.pending, chosen, chosen+1)
	// 同租户移到队尾，刚服务的项目排在该租户其他项目之后，保持各项目内顺序。
	// 队列最多两倍并发上限，在栈上重排并复用原队列。
	var scratch [2 * maxSlots]*ticket
	rest := scratch[:0]
	for priority := range 3 {
		for _, q := range g.pending {
			rank := 0
			if q.tenant == tenant {
				rank = 1
				if q.project == project {
					rank = 2
				}
			}
			if rank == priority {
				rest = append(rest, q)
			}
		}
	}
	copy(g.pending, rest)
	g.lastTenant = tenant
	g.last = t.project
	close(t.ready)
}
func (g *scheduler) count() int { g.Lock(); defer g.Unlock(); return g.active }
func (g *scheduler) enter(ctx context.Context, p int) bool {
	return g.enterTenant(ctx, p, "")
}

func (g *scheduler) enterTenant(ctx context.Context, p int, tenant string) bool {
	return g.enterClass(ctx, p, tenant, false)
}
func backgroundProject(project int) bool {
	for _, id := range strings.Split(os.Getenv("NEXUS_BACKGROUND_PROJECTS"), ",") {
		if strings.TrimSpace(id) == strconv.Itoa(project) {
			return true
		}
	}
	return false
}

func (g *scheduler) enterClass(ctx context.Context, p int, tenant string, long bool) bool {
	if ctx.Err() != nil {
		return false
	}
	g.Lock()
	if g.active < g.capacityLocked() {
		g.active++
		g.last = p
		g.lastTenant = tenant
		g.Unlock()
		return true
	}
	// 单租户最多占用一半等待队列。已在执行的请求不抢占，收缩时仅拒绝新增。
	waiting := 0
	for _, other := range g.pending {
		if other.project == p || (tenant != "" && other.tenant == tenant) {
			waiting++
		}
	}
	if waiting >= g.capacityLocked() {
		projectQueueRejected.Add(1)
		g.Unlock()
		return false
	}
	if len(g.pending) >= 2*g.capacityLocked() {
		g.Unlock()
		return false
	}
	_, batch := ctx.Value(ownerContext{}).(ticketOwner)
	// 批量评测或离线索引项目只由运维分类，外部请求头不能提升优先级。
	batch = batch || backgroundProject(p)
	t := &ticket{long: long, since: time.Now(), tenant: tenant, batch: batch, project: p, ready: make(chan struct{})}
	g.pending = append(g.pending, t)
	g.Unlock()
	timer := time.NewTimer(120 * time.Millisecond)
	defer timer.Stop()
	select {
	case <-t.ready:
		return true
	case <-ctx.Done():
	case <-timer.C:
	}
	g.Lock()
	for i, q := range g.pending {
		if t == q {
			g.pending = slices.Delete(g.pending, i, i+1)
			g.Unlock()
			return false
		}
	}
	g.Unlock()
	g.release()
	return false
}

func trusted(r *http.Request) bool {
	token := os.Getenv("CONTROL_SERVICE_TOKEN")
	return token != "" && subtle.ConstantTimeCompare([]byte(token), []byte(r.Header.Get("X-Service"))) == 1
}
func nodes(w http.ResponseWriter, r *http.Request) {
	if !trusted(r) {
		w.WriteHeader(403)
		return
	}
	writeJSON(w, 200, pool.view())
}

var labSlot = make(chan struct{}, 1)

type sample struct {
	Node int     `json:"node"`
	Ms   float64 `json:"ms"`
	OK   bool    `json:"ok"`
}

func quantile(values []float64, percent int) float64 {
	if len(values) == 0 {
		return 0
	}
	sort.Float64s(values)
	return values[(len(values)*percent+99)/100-1]
}

// 实验仅走隔离的本机模拟池，不读取租户密钥，也不能触发外部模型。
func experiment(w http.ResponseWriter, r *http.Request) {
	if !trusted(r) {
		w.WriteHeader(403)
		return
	}
	select {
	case labSlot <- struct{}{}:
		defer func() { <-labSlot }()
	default:
		w.WriteHeader(429)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 3500*time.Millisecond)
	defer cancel()
	results := []any{}
	for _, strategy := range []string{"round", "least", "prefix", "adaptive"} {
		local := newPool()
		for i, n := range pool.view() {
			local.health(i, n.Healthy)
		}
		rows := make([]sample, 12)
		start := time.Now()
		for offset := 0; offset < len(rows); offset += 3 {
			var group sync.WaitGroup
			for j := offset; j < offset+3; j++ {
				group.Add(1)
				go func(j int) {
					defer group.Done()
					c := Chat{Model: alias, Messages: []Message{{"user", "固定前缀" + strconv.Itoa(j%2)}}, Max: 8}
					i, done := local.pick(Rules{A: 1, B: 1, C: 1, Strategy: strategy}, c)
					if i < 0 {
						return
					}
					ok := false
					defer func() { done(ok) }()
					req, err := request(ctx, Route{Provider: "mock", Model: "mock-chat"}, c)
					if err != nil {
						return
					}
					req.URL, _ = req.URL.Parse(urls[i])
					before := time.Now()
					// 仅在隔离实验中模拟第三条链路额外延迟，不影响实际副本和探针。
					if i == 2 {
						select {
						case <-time.After(40 * time.Millisecond):
						case <-ctx.Done():
							return
						}
					}
					resp, err := upstream.Do(req)
					if err == nil {
						defer resp.Body.Close()
						var out struct{ Choices []struct{ Message Message } }
						ok = resp.StatusCode == 200 && json.NewDecoder(io.LimitReader(resp.Body, 65536)).Decode(&out) == nil && len(out.Choices) > 0 && out.Choices[0].Message.Content != ""
					}
					rows[j] = sample{i + 1, float64(time.Since(before).Microseconds()) / 1000, ok}
				}(j)
			}
			group.Wait()
		}
		elapsed := time.Since(start).Seconds()
		var values []float64
		for _, v := range rows {
			if v.OK {
				values = append(values, v.Ms)
			}
		}
		results = append(results, map[string]any{"strategy": strategy, "samples": rows, "ok": len(values), "p50": quantile(values, 50), "p95": quantile(values, 95), "p99": quantile(values, 99), "rps": float64(len(values)) / elapsed})
	}
	writeJSON(w, 200, map[string]any{"dataset": "mock-skew-v2", "concurrency": 3, "results": results})
}
