package main

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/sha256"
	"embed"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"io"
	"log"
	"math"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
)

//go:embed vector.sql
var schema embed.FS

const embeddingModel = "text-embedding-3-small"
const embeddingVersion = embeddingModel + "/512/v1"

type vectorStore struct {
	pool *pgxpool.Pool
	box  cipher.AEAD
}
type probeVector struct{ scope, digest, vec string }

var vectors *vectorStore
var vectorHits, vectorErrors, embeddingTokens atomic.Int64

func hashText(v string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(v))) }
func vectorDB(ctx context.Context) (*vectorStore, error) {
	cfg, e := pgxpool.ParseConfig("postgres://nexus@127.0.0.1:19433/nexus_vectors?sslmode=disable")
	if e != nil {
		return nil, e
	}
	cfg.ConnConfig.Password = os.Getenv("DB_PASSWORD")
	cfg.MaxConns = 4
	pool, e := pgxpool.NewWithConfig(ctx, cfg)
	if e != nil {
		return nil, e
	}
	ddl, _ := schema.ReadFile("vector.sql")
	if _, e = pool.Exec(ctx, string(ddl)); e != nil {
		pool.Close()
		return nil, e
	}
	key := sha256.Sum256([]byte("nexus/vector/" + os.Getenv("CONTROL_SERVICE_TOKEN")))
	block, _ := aes.NewCipher(key[:])
	box, _ := cipher.NewGCMWithRandomNonce(block)
	return &vectorStore{pool, box}, nil
}
func initVectors() {
	if os.Getenv("DB_PASSWORD") == "" {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	var e error
	vectors, e = vectorDB(ctx)
	if e == nil {
		go func() {
			for range time.Tick(time.Minute) {
				ctx, cancel := context.WithTimeout(context.Background(), time.Second)
				_, err := vectors.pool.Exec(ctx, "delete from vector_answer where expires<=now(); delete from conversation_memory where expires<=now();delete from context_state where expires<=now()")
				cancel()
				if err != nil {
					vectorErrors.Add(1)
				}
			}
		}()
	}
	if e != nil {
		log.Print("向量服务不可用，保留普通推理")
		vectorErrors.Add(1)
	}
}

// 嵌入按 UTC 日独立限额，出站前串行预留，失败不重发。
func (v *vectorStore) embed(ctx context.Context, id string, p int, inputs []string) ([]string, int, error) {
	key := openAIKey()
	if key == "" || !budgetOwner() {
		return nil, 0, errors.New("未启用嵌入")
	}
	budget := 0
	for _, s := range inputs {
		budget += len(s) + 8
	}
	e := pgx.BeginFunc(ctx, v.pool, func(tx pgx.Tx) error {
		if _, e := tx.Exec(ctx, "select pg_advisory_xact_lock(70322,$1)", p); e != nil {
			return e
		}
		tag, e := tx.Exec(ctx, `insert into embedding_usage(request_id,project,reserved)
 select $1,$2,$3 where (select coalesce(sum(coalesce(tokens,reserved)),0) from embedding_usage where project=$2 and started>=date_trunc('day',now(),'UTC'))+$3::int<=20000`, id, p, budget)
		if e != nil {
			return e
		}
		if tag.RowsAffected() != 1 {
			return errors.New("嵌入日限额")
		}
		return nil
	})
	if e != nil {
		return nil, 0, e
	}
	data, _ := json.Marshal(map[string]any{"model": embeddingModel, "dimensions": 512, "input": inputs, "encoding_format": "float"})
	req, _ := http.NewRequestWithContext(ctx, "POST", "https://api.openai.com/v1/embeddings", bytes.NewReader(data))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+key)
	resp, e := (&http.Client{CheckRedirect: noRedirect}).Do(req)
	if e != nil {
		return nil, 0, e
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, 0, fmt.Errorf("embedding status %d", resp.StatusCode)
	}
	var result struct {
		Model string
		Data  []struct {
			Index     int
			Embedding []float32
		}
		Usage struct {
			Tokens int `json:"total_tokens"`
		}
	}
	if json.NewDecoder(io.LimitReader(resp.Body, 4<<20)).Decode(&result) != nil || result.Model != embeddingModel || result.Usage.Tokens <= 0 || len(result.Data) != len(inputs) {
		return nil, 0, errors.New("嵌入响应不完整")
	}
	out := make([]string, len(inputs))
	for _, d := range result.Data {
		if d.Index < 0 || d.Index >= len(out) || out[d.Index] != "" || len(d.Embedding) != 512 {
			return nil, 0, errors.New("向量维度或编号错误")
		}
		var norm float64
		for _, x := range d.Embedding {
			norm += float64(x) * float64(x)
		}
		if math.Abs(norm-1) > .02 {
			return nil, 0, errors.New("向量异常")
		}
		raw, _ := json.Marshal(d.Embedding)
		out[d.Index] = string(raw)
	}
	_, e = v.pool.Exec(ctx, "update embedding_usage set tokens=$2 where request_id=$1", id, result.Usage.Tokens)
	embeddingTokens.Add(int64(result.Usage.Tokens))
	return out, result.Usage.Tokens, e
}

// 只在单一主题的定义类查询中检索。否定、数字、条件、格式要求和多行文本直接绕过。
var questionForm = regexp.MustCompile(`^(?:请问[，,]?)?(?:什么是|什么叫|解释一下|请介绍|简述|介绍一下|如何理解|请解释)?([\p{Han}A-Za-z]{2,16}?)(?:是什么|指什么|的含义|是什么意思|是啥|的定义|是什么概念)?[？?。]?$`)
var risky = regexp.MustCompile(`不|否|非|无|没|别|如何配置|区别|举例|只有|不要|以及|和|还是|或者|最新|今日|现在|英文|中文|回答|格式|多少|哪个|怎么|为什么|仅|用一句|请用`)

func vectorTopic(text string) string {
	if risky.MatchString(text) {
		return ""
	}
	m := questionForm.FindStringSubmatch(text)
	if m == nil || m[1] == strings.TrimRight(text, "？?。") {
		return ""
	}
	switch m[1] {
	case "LLM":
		return "大语言模型"
	case "AI":
		return "人工智能"
	}
	return m[1]
}
func (v *vectorStore) search(parent context.Context, k Key, r Route, c Chat, rid string, w http.ResponseWriter, policy strategy, admit func() bool) (probeVector, answer, bool) {
	var probe probeVector
	text := c.Messages[0].Content
	task, topic, floor := taskScope(text)
	if topic == "" {
		return probe, answer{}, false
	}
	ctx, cancel := context.WithTimeout(parent, 8*time.Second)
	defer cancel()
	var cutoff float64
	if e := v.pool.QueryRow(ctx, "select greatest(base.cutoff,coalesce(s.cutoff,$3::float8)) from vector_policy base left join vector_policy s on s.model=$2 where base.model=$1", embeddingVersion, embeddingVersion+"/"+task, floor).Scan(&cutoff); e != nil {
		if !errors.Is(e, pgx.ErrNoRows) {
			vectorErrors.Add(1)
		}
		return probe, answer{}, false
	}
	// 人工标错后只收紧该项目和意图，完全相同的误命中会暂时停用向量复用。
	cutoff = max(cutoff, floor, policy.Cutoff, policy.Feedback[task])
	w.Header().Set("X-Vector-Task", task)
	// 短缩写歧义大，提高阈值，不降低已校准的安全下限。
	if len([]rune(topic)) <= 2 {
		cutoff = max(cutoff, 0.90)
	}
	w.Header().Set("X-Vector-Threshold", fmt.Sprintf("%.5f", cutoff))
	probe.digest = hashText(embeddingVersion + text)
	e := v.pool.QueryRow(ctx, "select features::text from embedding_catalog where digest=$1", probe.digest).Scan(&probe.vec)
	if errors.Is(e, pgx.ErrNoRows) && r.Provider == "openai" && k.Project == 1 && os.Getenv("NEXUS_EMBEDDINGS") == "1" && (c.Max <= 32 || openAIWorkspace()) {
		if !admit() {
			return probeVector{}, answer{}, false
		}
		var arr []string
		var n int
		w.Header().Set("X-Embedding-Tokens", "-1")
		arr, n, e = v.embed(ctx, rid, k.Project, []string{text})
		if e == nil {
			probe.vec = arr[0]
			w.Header().Set("X-Embedding-Tokens", fmt.Sprint(n))
		}
	}
	if e != nil {
		if !errors.Is(e, pgx.ErrNoRows) {
			vectorErrors.Add(1)
		}
		return probeVector{}, answer{}, false
	}
	scope, _ := json.Marshal([]any{embeddingVersion, policy.Version, r.GuardVersion, k.Project, k.ID, r.Provider, r.Revision, r.Model, c.Max, task, topic})
	probe.scope = hashText(string(scope))
	w.Header().Set("X-Vector-Cluster", probe.scope[:16])
	rows, err := v.pool.Query(ctx, `select digest,payload,1-(features <=> $2::vector) sim from vector_answer where scope=$1 and expires>now() order by (digest=$3) desc, features <=> $2::vector,digest limit 8`, probe.scope, probe.vec, probe.digest)
	if err != nil {
		vectorErrors.Add(1)
		return probe, answer{}, false
	}
	defer rows.Close()
	var a answer
	best, similarity := -1.0, 0.0
	var bad []string
	for rows.Next() {
		var digest string
		var encrypted []byte
		var sim float64
		if rows.Scan(&digest, &encrypted, &sim) != nil {
			return probe, answer{}, false
		}
		raw, err := v.box.Open(nil, nil, encrypted, []byte(probe.scope+digest))
		var candidate answer
		if err != nil || json.Unmarshal(raw, &candidate) != nil {
			bad = append(bad, digest)
			continue
		}
		if _, ok := cleanAnswer(candidate); !ok {
			bad = append(bad, digest)
			continue
		}
		if score, ok := rankCandidate(candidate, sim, cutoff, topic, digest == probe.digest); ok && score > best {
			best, similarity, a = score, sim, candidate
		}
	}
	if rows.Err() != nil {
		vectorErrors.Add(1)
		return probe, answer{}, false
	}
	if len(bad) > 0 {
		w.Header().Set("X-Cache-Quarantine", "1")
		if _, err = v.pool.Exec(ctx, "delete from vector_answer where scope=$1 and digest=any($2::text[])", probe.scope, bad); err != nil {
			vectorErrors.Add(1)
		}
	}
	if best < 0 {
		return probe, answer{}, false
	}
	w.Header().Set("X-Vector-Similarity", fmt.Sprintf("%.5f", similarity))
	vectorHits.Add(1)
	return probe, a, true
}
func (v *vectorStore) store(probe probeVector, a answer) {
	if probe.scope == "" || len(a.Choices) == 0 {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 500*time.Millisecond)
	defer cancel()
	b, _ := json.Marshal(a)
	payload := v.box.Seal(nil, nil, b, []byte(probe.scope+probe.digest))
	_, e := v.pool.Exec(ctx, `insert into vector_answer values($1,$2,$3::vector,$4,$5) on conflict(scope,digest) do update set features=excluded.features,payload=excluded.payload,expires=excluded.expires`, probe.scope, probe.digest, probe.vec, payload, a.Until)
	if e != nil {
		vectorErrors.Add(1)
	}
}

// 控制面已经校验成员权限，只向其返回本项目当天嵌入消耗以及公开语料的校准结果。
func vectorStatus(w http.ResponseWriter, r *http.Request) {
	if !trusted(r) {
		w.WriteHeader(403)
		return
	}
	p, e := strconv.Atoi(r.URL.Query().Get("project"))
	if e != nil || p <= 0 {
		w.WriteHeader(400)
		return
	}
	if vectors == nil {
		w.WriteHeader(503)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), time.Second)
	defer cancel()
	var report []byte
	var n, unknown int64
	e = vectors.pool.QueryRow(ctx, `select (select report from vector_policy where model=$1),
 coalesce(sum(tokens),0),coalesce(sum(reserved) filter(where tokens is null),0)
 from embedding_usage where project=$2 and started>=date_trunc('day',now(),'UTC')`, embeddingVersion, p).Scan(&report, &n, &unknown)
	if e != nil {
		w.WriteHeader(503)
		return
	}
	writeJSON(w, 200, map[string]any{"model": embeddingModel, "policy": json.RawMessage(report), "tokens": n, "reserved": unknown, "nano": 20 * n, "online": p == 1 && os.Getenv("NEXUS_EMBEDDINGS") == "1" && os.Getenv("NEXUS_PROVIDER") == "openai"})
}
