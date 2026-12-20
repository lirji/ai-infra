package main

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	bolt "go.etcd.io/bbolt"
)

const (
	leased    = "leased"
	queued    = "queued"
	running   = "running"
	succeeded = "succeeded"
	jobFailed = "failed"
	uncertain = "unknown"
	stopped   = "cancelled"
	lifetime  = 24 * time.Hour
)

type batchInput struct {
	Priority int      `json:"priority,omitempty"`
	Prompts  []string `json:"prompts"`
	Max      int      `json:"max_tokens"`
	Auto     bool     `json:"auto"`
	Cache    bool     `json:"cache"`
}
type itemResult struct {
	Replay   bool   `json:"replayable,omitempty"`
	Worker   string `json:"worker,omitempty"`
	Until    int64  `json:"lease_until,omitempty"`
	State    string `json:"state"`
	Attempts int    `json:"attempts"`
	Text     string `json:"text,omitempty"`
	Error    string `json:"error,omitempty"`
	ID       string `json:"request_id,omitempty"`
	Revision string `json:"revision,omitempty"`
	Reason   string `json:"reason,omitempty"`
	Cache    string `json:"cache,omitempty"`
	Next     int64  `json:"next,omitempty"`
}
type ticketOwner struct {
	Key               string
	Project, Revision int
	Provider          string
}
type batch struct {
	Owner       ticketOwner
	Input       batchInput
	Hash        [32]byte
	Created     int64
	RetainUntil int64
	Items       []itemResult
}
type jobs struct {
	sync.Mutex
	db                       *bolt.DB
	pool                     *pgxpool.Pool
	tx                       pgx.Tx
	ctx                      context.Context
	box                      cipher.AEAD
	all                      map[string]batch
	lastProject              int
	projectCount, ownerCount int
	summaries                []batchSummary
	reindex                  bool
}

var jobBucket = []byte("inference-v1")
var jobRetries, jobUnknown atomic.Int64
var idemPattern = regexp.MustCompile("^[a-zA-Z0-9_-]{8,96}$")

// 每条记录以批次编号作为附加认证数据。文件只存密文，不保存用户密钥。
func jobCipher(secret string) (cipher.AEAD, error) {
	key := sha256.Sum256([]byte("nexus/batches/v1/" + secret))
	block, err := aes.NewCipher(key[:])
	if err != nil {
		return nil, err
	}
	return cipher.NewGCMWithRandomNonce(block)
}
func openJobs(path, secret string) (*jobs, error) {
	box, err := jobCipher(secret)
	if err != nil {
		return nil, err
	}
	db, err := bolt.Open(path, 0600, &bolt.Options{Timeout: time.Second})
	if err != nil {
		return nil, err
	}
	q := &jobs{db: db, box: box, all: map[string]batch{}}
	err = db.Update(func(tx *bolt.Tx) error {
		b, e := tx.CreateBucketIfNotExists(jobBucket)
		if e != nil {
			return e
		}
		return b.ForEach(func(k, v []byte) error {
			raw, e := box.Open(nil, nil, v, k)
			if e != nil {
				return e
			}
			var j batch
			if e = json.Unmarshal(raw, &j); e != nil {
				return e
			}
			q.all[string(k)] = j
			return nil
		})
	})
	if err == nil {
		for id, j := range q.all {
			for i, t := range j.Items {
				// 崩溃可能发生在上游已接收后，不能猜测计费状态。
				if t.State == leased {
					j.Items[i] = itemResult{State: queued, Attempts: t.Attempts}
				}
				if t.State == running {
					j.Items[i].State = uncertain
					j.Items[i].Error = "worker_interrupted"
					jobUnknown.Add(1)
				}
			}
			if err = q.save(id, j); err != nil {
				break
			}
		}
	}
	if err != nil {
		db.Close()
		return nil, err
	}
	return q, nil
}

// 持锁写入，提交成功后才对读者发布新状态。
func (q *jobs) save(id string, j batch) error {
	raw, e := json.Marshal(j)
	if e != nil {
		return e
	}
	data := q.box.Seal(nil, nil, raw, []byte(id))
	if q.tx != nil {
		e = q.persist(id, j, data)
	} else {
		e = q.db.Update(func(tx *bolt.Tx) error { return tx.Bucket(jobBucket).Put([]byte(id), data) })
	}
	if e == nil {
		q.all[id] = j
	}
	return e
}
func (q *jobs) prune(now int64) error {
	for id, j := range q.all {
		if now < max(j.RetainUntil, j.Created+int64(lifetime/time.Second)) {
			continue
		}
		// 到期未出站的任务明确失败，给调用方留出核对窗口。
		j = j.copy()
		active, changed := false, false
		for i, t := range j.Items {
			if t.State == running {
				active = true
			}
			if t.State == queued || t.State == leased {
				j.Items[i].State = jobFailed
				j.Items[i].Error = "queue_expired"
				j.Items[i].Until = 0
				changed = true
			}
		}
		if changed || active {
			j.RetainUntil = now + int64(lifetime/time.Second)
			if err := q.save(id, j); err != nil {
				return err
			}
			continue
		}
		var e error
		if q.tx != nil {
			_, e = q.tx.Exec(q.ctx, "delete from batch_cipher where id=$1", id)
		} else {
			e = q.db.Update(func(tx *bolt.Tx) error { return tx.Bucket(jobBucket).Delete([]byte(id)) })
		}
		if e != nil {
			return e
		}
		delete(q.all, id)
	}
	return nil
}
func (j batch) copy() batch { j.Items = append([]itemResult(nil), j.Items...); return j }
func (j batch) result(id string) any {
	done := true
	for _, t := range j.Items {
		if t.State == queued || t.State == running || t.State == leased {
			done = false
		}
	}
	return map[string]any{"id": id, "items": j.Items, "done": done, "priority": j.Input.Priority, "created": j.Created}
}
func validInput(in batchInput, r Route) bool {
	if in.Priority < 0 || in.Priority > 1 || len(in.Prompts) < 1 || len(in.Prompts) > 16 || in.Max < 1 || in.Max > 2048 {
		return false
	}
	if r.Provider != "mock" && (r.Provider != "openai" || (!openAIWorkspace() && in.Max > 32) || os.Getenv("NEXUS_PROVIDER") != "openai") {
		return false
	}
	for _, v := range in.Prompts {
		if strings.TrimSpace(v) == "" || len(v) > 2048 || r.Provider == "openai" && !openAIWorkspace() && len(v) > 512 {
			return false
		}
	}
	return true
}
func (q *jobs) handle(w http.ResponseWriter, r *http.Request) {
	s := current.Load()
	if s == nil || s.Until <= time.Now().Unix() {
		fail(w, 503, "policy_unavailable")
		return
	}
	k, route, ok := resolve(s, r.Header.Get("Authorization"))
	if !ok {
		fail(w, 401, "invalid_key")
		return
	}
	if p := r.Header.Get("X-Expected-Project"); p != "" && p != fmt.Sprint(k.Project) {
		fail(w, 403, "scope_denied")
		return
	}
	if r.Method == http.MethodPost && openAIWorkspace() && route.Provider != "openai" {
		fail(w, 403, "provider_disabled")
		return
	}
	id := r.PathValue("id")
	var in batchInput
	w.Header().Set("Cache-Control", "no-store")
	if r.Method == http.MethodPost && id != "" {
		q.replay(w, r, id, k, route)
		return
	}
	if r.Method == http.MethodPost {
		idem := r.Header.Get("Idempotency-Key")
		dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10))
		dec.DisallowUnknownFields()
		if !idemPattern.MatchString(idem) || dec.Decode(&in) != nil || dec.Decode(new(any)) != io.EOF || !validInput(in, route) {
			fail(w, 400, "invalid_batch")
			return
		}
		id = fmt.Sprintf("%x", sha256.Sum256([]byte(k.ID+"/"+idem)))
	}
	if current.Load().Version != s.Version || !k.Expires.After(time.Now()) || s.Until <= time.Now().Unix() {
		fail(w, 503, "policy_unavailable")
		return
	}
	var status int
	var code string
	var data any
	if err := q.scoped(r.Method, id, k, func(v *jobs) error {
		status, code, data = v.apply(r, id, in, k, route)
		return nil
	}); err != nil {
		fail(w, 503, "storage_unavailable")
		return
	}
	if code != "" {
		fail(w, status, code)
		return
	}
	writeJSON(w, status, data)
}

// 锁内只处理本地状态，慢客户端不会阻塞任务保存。
func (q *jobs) apply(r *http.Request, id string, in batchInput, k Key, route Route) (int, string, any) {
	q.Lock()
	defer q.Unlock()
	if q.prune(time.Now().Unix()) != nil {
		return 503, "storage_unavailable", nil
	}
	if r.Method != http.MethodPost && id == "" {
		return 200, "", q.list(k)
	}
	j, found := q.all[id]
	if found && (j.Owner.Key != k.ID || j.Owner.Project != k.Project) {
		return 404, "batch_not_found", nil
	}
	if r.Method == http.MethodPost {
		raw, _ := json.Marshal(in)
		hash := sha256.Sum256(raw)
		if found && hash != j.Hash {
			return 409, "idempotency_conflict", nil
		}
		if !found {
			count := 0
			for _, b := range q.all {
				if b.Owner.Key == k.ID {
					count++
				}
			}
			if (q.tx == nil && (len(q.all) >= 128 || count >= 16)) || (q.tx != nil && (q.projectCount >= 512 || q.ownerCount >= 64)) {
				return 429, "batch_limit", nil
			}
			j = batch{Owner: ticketOwner{k.ID, k.Project, route.Revision, route.Provider}, Hash: hash, Input: in, Created: time.Now().Unix()}
			for range in.Prompts {
				j.Items = append(j.Items, itemResult{State: queued})
			}
			if q.save(id, j) != nil {
				return 503, "storage_unavailable", nil
			}
		}
		return 202, "", j.result(id)
	}
	if !found {
		return 404, "batch_not_found", nil
	}
	if r.Method == "DELETE" {
		j = j.copy()
		for i, t := range j.Items {
			if t.State == queued || t.State == leased {
				j.Items[i].State = stopped
				j.Items[i].Until = 0
			}
		}
		if q.save(id, j) != nil {
			return 503, "storage_unavailable", nil
		}
	}
	return 200, "", j.result(id)
}

type batchSummary struct {
	ID        string `json:"id"`
	Created   int64  `json:"created"`
	Total     int    `json:"total"`
	Finished  int    `json:"finished"`
	Succeeded int    `json:"succeeded"`
	Unknown   int    `json:"unknown"`
}

// 列表只返回当前密钥的进度，不加载提示词和结果正文到响应。
func (q *jobs) list(k Key) any {
	rows := append([]batchSummary{}, q.summaries...)
	for id, b := range q.all {
		if b.Owner.Project != k.Project || b.Owner.Key != k.ID {
			continue
		}
		row := batchSummary{ID: id, Created: b.Created, Total: len(b.Items)}
		for _, item := range b.Items {
			switch item.State {
			case queued, running, leased:
				continue
			case succeeded:
				row.Succeeded++
			case uncertain:
				row.Unknown++
			}
			row.Finished++
		}
		rows = append(rows, row)
	}
	sort.Slice(rows, func(i, j int) bool {
		if rows[i].Created == rows[j].Created {
			return rows[i].ID < rows[j].ID
		}
		return rows[i].Created > rows[j].Created
	})
	return map[string]any{"batches": rows}
}

// 只有进程内工作器能构造身份。执行时重新检查密钥、分桶及渠道，禁止排队期间切换付费目标。
type ownerContext struct{}

func authorize(r *http.Request, s *Snapshot) (Key, Route, bool) {
	owner, internal := r.Context().Value(ownerContext{}).(ticketOwner)
	if !internal {
		return resolve(s, r.Header.Get("Authorization"))
	}
	i, found := s.byID[owner.Key]
	k, target, ok := s.target(i, found)
	if ok && k.Project == owner.Project && target.Revision == owner.Revision && target.Provider == owner.Provider {
		return k, target, true
	}
	return Key{}, Route{}, false
}

// 非流式内部调用沿用网关校验、计量与错误契约，不经外部 HTTP 端口。
type jobResponse struct {
	headers http.Header
	Code    int
	Body    bytes.Buffer
}

func (w *jobResponse) Header() http.Header         { return w.headers }
func (w *jobResponse) WriteHeader(status int)      { w.Code = status }
func (w *jobResponse) Write(b []byte) (int, error) { return w.Body.Write(b) }
func execute(j batch, i int) itemResult            { return decodeJob(j.Items[i], invoke(j, i)) }
func invoke(j batch, i int) *jobResponse {
	t := j.Items[i]
	in := j.Input
	raw, _ := json.Marshal(Chat{Model: alias, Max: in.Max, Messages: []Message{{"user", in.Prompts[i]}}})
	ctx := context.WithValue(context.Background(), ownerContext{}, j.Owner)
	r, err := http.NewRequestWithContext(ctx, "POST", "/v1/chat/completions", bytes.NewReader(raw))
	if err != nil {
		w := &jobResponse{headers: make(http.Header)}
		fail(w, 400, "invalid_request")
		return w
	}
	if in.Auto {
		r.Header.Set("X-Nexus-Route", "auto")
	}
	if in.Cache {
		r.Header.Set("X-Nexus-Cache", "semantic")
	}
	w := &jobResponse{Code: 200, headers: make(http.Header)}
	inferWithID(w, r, t.ID)

	return w
}
func decodeJob(t itemResult, w *jobResponse) itemResult {
	t.Until = 0
	t.Revision = w.Header().Get("X-Route-Revision")
	t.Reason = w.Header().Get("X-Route-Reason")
	t.Cache = w.Header().Get("X-Nexus-Cache")
	var res struct {
		Choices []struct{ Message Message }
		Error   struct{ Code string }
	}
	t.State = jobFailed
	t.Error = "invalid_response"
	if json.Unmarshal(w.Body.Bytes(), &res) != nil {
		return t
	}
	if w.Code == 200 && len(res.Choices) > 0 {
		if len(res.Choices[0].Message.Content) > 32768 {
			t.Error = "result_too_large"
			return t
		}
		t.State = succeeded
		t.Error = ""
		t.Text = res.Choices[0].Message.Content
		return t
	}
	t.Error = res.Error.Code
	switch t.Error {
	case "policy_unavailable", "gateway_concurrency_limit", "circuit_open", "no_replica", "storage_unavailable":
		if t.Attempts < 3 {
			t.State = queued
			t.Next = time.Now().Unix() + int64(1<<t.Attempts)
			jobRetries.Add(1)
		}
	case "upstream_error", "upstream_timeout":
		t.State = uncertain
		jobUnknown.Add(1)
	}
	return t
}
func (q *jobs) claim() (string, batch, int, error) {
	q.Lock()
	defer q.Unlock()
	now := time.Now().Unix()
	if e := q.prune(now); e != nil {
		return "", batch{}, 0, e
	}
	// 按项目编号循环，每个项目优先领取最早可执行批次，退避项不阻塞其他条目。
	id, index := q.pick(now)
	if id == "" {
		return "", batch{}, 0, nil
	}
	j := q.all[id].copy()
	t := j.Items[index]
	// 每次尝试单独分配编号，发生崩溃仍能与用量日志核对。
	j.Items[index] = itemResult{State: running, Attempts: t.Attempts + 1, ID: newRequestID()}
	if err := q.save(id, j); err != nil {
		return "", batch{}, 0, err
	}
	q.lastProject = j.Owner.Project
	return id, j, index, nil
}

func (q *jobs) pick(now int64) (string, int) {
	var selected string
	var idx int
	for id, b := range q.all {
		// 同批次按顺序处理，跨批次可并行。
		active := false
		for _, t := range b.Items {
			if t.State == leased || t.State == running {
				active = true
				break
			}
		}
		if active {
			continue
		}
		for i, t := range b.Items {
			if t.State != queued || t.Next > now {
				continue
			}
			if selected == "" || q.precedes(id, selected) {
				selected, idx = id, i
			}
			break
		}
	}
	return selected, idx
}

func (q *jobs) precedes(a, b string) bool {
	x, y := q.all[a], q.all[b]
	left, right := x.Owner.Project, y.Owner.Project
	if (left > q.lastProject) != (right > q.lastProject) {
		return left > q.lastProject
	}
	if left != right {
		return left < right
	}
	if x.Created != y.Created {
		return x.Created < y.Created
	}
	return a < b
}
func (q *jobs) work() {
	for range time.Tick(200 * time.Millisecond) {
		if s := current.Load(); s == nil || s.Until <= time.Now().Unix() {
			continue
		}
		id, j, i, e := q.claim()
		if e != nil {
			log.Print("队列领取失败")
			continue
		}
		if id == "" {
			continue
		}
		t := execute(j, i)
		// 与并发取消合并。落盘失败只重试保存，不再次执行推理。
		for {
			q.Lock()
			latest := q.all[id].copy()
			latest.Items[i] = t
			e = q.save(id, latest)
			q.Unlock()
			if e == nil {
				break
			}
			log.Print("队列终态待保存")
			time.Sleep(time.Second)
		}
	}
}

var batchQueueAge, batchQueued atomic.Int64

func (q *jobs) observeQueue(now int64) {
	var age, count int64
	for _, j := range q.all {
		for _, t := range j.Items {
			if t.State == queued {
				count++
				age = max(age, now-j.Created)
			}
		}
	}
	batchQueueAge.Store(age)
	batchQueued.Store(count)
}

func registerJobs(mux *http.ServeMux) error {
	var q *jobs
	var e error
	switch os.Getenv("NEXUS_BATCH_STORE") {
	case "postgres":
		q, e = sharedJobs("nexus", os.Getenv("CONTROL_SERVICE_TOKEN"))
	case "", "local":
		q, e = openJobs(filepath.Join(dir, "batches.db"), os.Getenv("CONTROL_SERVICE_TOKEN"))
	default:
		return errors.New("未知批次存储")
	}
	if e != nil {
		return errors.New("无法解密或打开批任务存储，请检查服务令牌和文件锁")
	}
	if q.pool != nil {
		readinessPool, e = probePool(q.pool)
		if e != nil {
			q.pool.Close()
			return e
		}
		platform = q.pool
		go gate.observePool(platform)
		initLayer()
		if l2 != nil && vectors != nil {
			go trackHot()
			go preheat()
		}
		// 每个共享网关另留一个心跳连接，调度事务饱和时仍可发布存活状态。
		cfg := q.pool.Config()
		cfg.MaxConns = 1
		db, err := pgxpool.NewWithConfig(context.Background(), cfg)
		if err != nil {
			return err
		}
		go pulse(db)
	}
	mux.HandleFunc("POST /v1/batches", q.handle)
	mux.HandleFunc("POST /v1/batches/{id}/replay", q.handle)
	mux.HandleFunc("GET /v1/batches", q.handle)
	mux.HandleFunc("GET /v1/batches/{id}", q.handle)
	mux.HandleFunc("DELETE /v1/batches/{id}", q.handle)
	if os.Getenv("NEXUS_WORKER_TOKEN") != "" {
		mux.HandleFunc("POST /internal/batch/{op}", q.workerAPI)
		go q.expireLoop()
	} else {
		go q.work()
	}
	return nil
}
