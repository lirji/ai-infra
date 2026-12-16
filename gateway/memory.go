package main

import (
	"context"
	"encoding/json"
	"net/http"
	"regexp"
	"strings"
	"time"
)

var volatileQuestion = regexp.MustCompile("(?i)最新|今天|今日|实时|现在|当前|刚刚|明天|昨天|今年|本周|此刻|latest|today|current|right now")

// 摘要只按密钥召回，客户端确认后才参与下一轮对话。删除不触发嵌入计费。
func memory(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json")
	s := current.Load()
	if s == nil || s.Until <= time.Now().Unix() || vectors == nil || !openAIWorkspace() {
		fail(w, 503, "memory_unavailable")
		return
	}
	k, route, ok := resolve(s, r.Header.Get("Authorization"))
	if !ok || k.Project != 1 || route.Provider != "openai" || r.Header.Get("X-Expected-Project") != "1" {
		fail(w, 403, "scope_denied")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	scope := memoOwner(k)
	if name := r.Header.Get("X-Nexus-Session"); name != "" {
		a, id, e := readMemo(r, k)
		if e != nil {
			fail(w, 400, "invalid_session")
			return
		}
		if r.Method == "DELETE" {
			tag, e := vectors.pool.Exec(ctx, "delete from context_state where scope=$1 and revision=$2", id, a.Revision)
			if e != nil {
				fail(w, 503, "memory_unavailable")
				return
			}
			writeJSON(w, 200, map[string]int64{"deleted": tag.RowsAffected()})
		} else {
			writeRecall(w, route, newRequestID(), a)
		}
		return
	}
	if r.Method == "DELETE" {
		tag, e := vectors.pool.Exec(ctx, "with sessions as (delete from context_state where owner=$1) delete from conversation_memory where scope=$1", scope)
		if e != nil {
			fail(w, 503, "memory_unavailable")
			return
		}
		json.NewEncoder(w).Encode(map[string]int64{"deleted": tag.RowsAffected()})
		return
	}
	var body struct {
		Op, Text string
		Days     int
	}
	if json.NewDecoder(http.MaxBytesReader(w, r.Body, 8192)).Decode(&body) != nil || strings.TrimSpace(body.Text) == "" || len(body.Text) > 4096 || (body.Op != "save" && body.Op != "search") {
		fail(w, 400, "invalid_memory")
		return
	}
	if body.Days == 0 {
		body.Days = 7
	}
	if body.Days != 1 && body.Days != 7 && body.Days != 30 {
		fail(w, 400, "invalid_retention")
		return
	}
	id := newRequestID()
	m := []Message{{Role: "user", Content: body.Text}}
	if !screenInput(w, route, id, m) {
		return
	}
	if !route.permitsModel() {
		fail(w, 403, "model_denied")
		return
	}
	if !claimTicket(w, r.Header, route, k, id, hashText(packed([]any{"memory", k.ID, body}))) {
		return
	}
	body.Text = m[0].Content
	vec, tokens, e := vectors.embed(ctx, id, k.Project, []string{body.Text})
	if e != nil || len(vec) != 1 {
		fail(w, 503, "embedding_unavailable")
		return
	}
	if current.Load().Version != s.Version || s.Until <= time.Now().Unix() || !k.Expires.After(time.Now()) {
		fail(w, 409, "policy_changed")
		return
	}
	result := map[string]any{"tokens": tokens}
	if body.Op == "save" {
		cipher := vectors.box.Seal(nil, nil, []byte(body.Text), []byte(scope+id))
		_, e = vectors.pool.Exec(ctx, "insert into conversation_memory(id,scope,features,payload,expires) values($1,$2,$3,$4,least($5::timestamptz,now()+$6::int*interval '1 day'))", id, scope, vec[0], cipher, k.Expires, body.Days)
		if e != nil {
			fail(w, 503, "memory_unavailable")
			return
		}
		result["id"] = id
	} else {
		rows, e := vectors.pool.Query(ctx, `select id::text,payload,1-(features <=> $2::vector) from conversation_memory where scope=$1 and expires>now() and features <=> $2::vector <=0.35 order by features <=> $2::vector limit 3`, scope, vec[0])
		if e != nil {
			fail(w, 503, "memory_unavailable")
			return
		}
		defer rows.Close()
		matches := []map[string]any{}
		for rows.Next() {
			var key string
			var data []byte
			var similarity float64
			if rows.Scan(&key, &data, &similarity) != nil {
				fail(w, 503, "memory_unavailable")
				return
			}
			raw, err := vectors.box.Open(nil, nil, data, []byte(scope+key))
			if err != nil {
				fail(w, 503, "memory_unavailable")
				return
			}
			matches = append(matches, map[string]any{"text": string(raw), "similarity": similarity})
		}
		if rows.Err() != nil {
			fail(w, 503, "memory_unavailable")
			return
		}
		result["matches"] = matches
	}
	writeRecall(w, route, id, result)
}

// 旧记忆可能早于输出策略。复核明文内容，避免修改持久化的摘要或签名。
func writeRecall(w http.ResponseWriter, route Route, id string, value any) {
	if route.Inspect {
		raw, err := json.Marshal(value)
		if err != nil || unsafeOutput(raw) {
			risk(route.Project, id, "OUTPUT", "BLOCK")
			fail(w, 403, "guard_denied")
			return
		}
	}
	writeJSON(w, 200, value)
}
