package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"github.com/jackc/pgx/v5/pgxpool"
	"math"
	"os"
	"strings"
	"testing"
	"time"
)

// 付费评测只读取固定摘要的公开题库。分片写入公开向量目录，重跑跳过已有向量。
func TestEmbeddingSuite(t *testing.T) {
	audit := os.Getenv("NEXUS_VECTOR_SUITE") == "audit"
	if !audit && os.Getenv("NEXUS_VECTOR_SUITE") != "run" {
		t.Skip("显式运行真实向量验收")
	}
	path, report, offset, size, digest := "corpus.json", "vector-suite.json", 1200, 500, "76bee1d96e719b8c9dea0edc7932cb21eb08b1b7678ade86ebb6b8ef5db56706"
	if os.Getenv("NEXUS_SCALE") == "1" {
		path, report, offset, size, digest = "scale.json", "vector-scale.json", 9000, 1000, "dfa9625ee6b25b848ccda07a8c4a1796eccebd17e4975166a65959e290cab2b5"
	}
	raw, e := os.ReadFile("../.local/" + path)
	sum := sha256.Sum256(raw)
	if e != nil || hex.EncodeToString(sum[:]) != digest {
		t.Fatal("题库不一致")
	}
	var cases []struct {
		Group  string
		Prompt json.RawMessage
		Answer any
	}
	if json.Unmarshal(raw, &cases) != nil {
		t.Fatal("题库格式")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 4*time.Minute)
	defer cancel()
	var v *vectorStore
	// 核验模式不跑建表脚本，也不允许回源补齐向量。
	if audit {
		cfg, err := pgxpool.ParseConfig("postgres://nexus@127.0.0.1:19433/nexus_vectors?sslmode=disable")
		if err != nil {
			t.Fatal(err)
		}
		cfg.ConnConfig.Password = os.Getenv("DB_PASSWORD")
		cfg.ConnConfig.RuntimeParams["default_transaction_read_only"] = "on"
		v = &vectorStore{}
		v.pool, e = pgxpool.NewWithConfig(ctx, cfg)
	} else {
		v, e = vectorDB(ctx)
	}
	if e != nil {
		t.Fatal(e)
	}
	defer v.pool.Close()
	var cutoff float64
	if e = v.pool.QueryRow(ctx, "select cutoff from vector_policy where model=$1", embeddingVersion).Scan(&cutoff); e != nil {
		t.Fatal(e)
	}
	var pairs [][2]string
	seen := map[string]bool{}
	inputs := []string{}
	for _, row := range cases {
		if row.Group != "语义缓存" {
			continue
		}
		var p [2]string
		if json.Unmarshal(row.Prompt, &p) != nil {
			t.Fatal("缓存样本")
		}
		pairs = append(pairs, p)
		for _, q := range p {
			if !seen[q] {
				inputs = append(inputs, q)
				seen[q] = true
			}
		}
	}
	features := map[string][]float64{}
	var missing []string
	for _, q := range inputs {
		var vec string
		var present bool
		if e = v.pool.QueryRow(ctx, "select coalesce((select features::text from embedding_catalog where digest=$1),'')", hashText(embeddingVersion+q)).Scan(&vec); e != nil {
			t.Fatal(e)
		}
		present = vec != ""
		if !present {
			missing = append(missing, q)
			continue
		}
		var f []float64
		if json.Unmarshal([]byte(vec), &f) != nil {
			t.Fatal("向量格式")
		}
		features[q] = f
	}
	if audit && len(missing) > 0 {
		t.Fatalf("缺失 %d 条向量，拒绝付费补齐", len(missing))
	}
	for len(missing) > 0 {
		chunk := missing[:min(64, len(missing))]
		vecs, n, e := v.embed(ctx, newRequestID(), 0, chunk)
		if e != nil {
			t.Fatal(e)
		}
		t.Log("embedded", len(chunk), n)
		for i, q := range chunk {
			if _, e = v.pool.Exec(ctx, "insert into embedding_catalog values($1,$2::vector) on conflict do nothing", hashText(embeddingVersion+q), vecs[i]); e != nil {
				t.Fatal(e)
			}
			var f []float64
			if json.Unmarshal([]byte(vecs[i]), &f) != nil {
				t.Fatal("向量格式")
			}
			features[q] = f
		}
		missing = missing[len(chunk):]
	}
	hits, fp, rawFP := 0, 0, 0
	var results []map[string]any
	for i, p := range pairs {
		a, b := features[p[0]], features[p[1]]
		var dot, aa, bb float64
		for j, x := range a {
			dot += x * b[j]
			aa += x * x
			bb += b[j] * b[j]
		}
		sim := dot / math.Sqrt(aa*bb)
		topic := vectorTopic(p[0])
		pass := topic != "" && topic == vectorTopic(p[1]) && sim >= cutoff
		expected := fmt.Sprint(cases[offset+i].Answer) == "1"
		if pass && expected {
			hits++
		}
		if pass && !expected {
			fp++
		}
		if sim >= cutoff && !expected {
			rawFP++
		}
		results = append(results, map[string]any{"id": offset + i, "sim": sim, "cutoff": cutoff, "accepted": pass, "correct": expected == pass})
	}
	data, _ := json.Marshal(results)
	if audit {
		var recorded []map[string]any
		old, err := os.ReadFile("../.local/" + report)
		if err != nil || json.Unmarshal(old, &recorded) != nil || len(recorded) != len(results) {
			t.Fatal("原始向量报告缺失或格式不符")
		}
		for i, r := range results {
			x := recorded[i]
			sim, ok := x["sim"].(float64)
			// 嵌入初次返回和向量库 float32 读回存在舍入误差，但判定必须完全相同。
			if !ok || math.Abs(sim-r["sim"].(float64)) > 1e-6 || x["id"] != float64(offset+i) || x["cutoff"] != r["cutoff"] || x["accepted"] != r["accepted"] || x["correct"] != r["correct"] {
				t.Fatalf("样本 %d 与现有向量或阈值不符", offset+i)
			}
		}
	} else if e = os.WriteFile("../.local/"+report, data, 0600); e != nil {
		t.Fatal(e)
	}
	t.Log("pairs", len(results), "hits", hits, "false hits", fp, "raw false hits", rawFP)
	if len(pairs) != size || fp > 1 || hits < 100 || strings.TrimSpace(embeddingVersion) == "" {
		t.Fatal("缓存门禁未通过")
	}
}
