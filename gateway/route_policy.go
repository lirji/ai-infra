package main

import "net/http"

// 对主网关实际匹配的模板分类。空模板交还标准库产生 404/405，未知注册不得进入业务处理。
func classifiedRoutes(mux *http.ServeMux) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, pattern := mux.Handler(r)
		switch pattern {
		case "", "GET /ready", "GET /metrics", "GET /internal/nodes", "GET /internal/vectors":
		case "POST /internal/experiment", "POST /internal/batch/{op}":
		case "GET /v1/models", "GET /v1/capabilities", "GET /v1/requests/{id}":
		case "GET /v1/batches", "POST /v1/batches", "GET /v1/batches/{id}", "DELETE /v1/batches/{id}", "POST /v1/batches/{id}/replay":
		case "POST /v1/memory", "DELETE /v1/memory":
		case "POST /v1/chat/completions", "POST /v1/embeddings", "POST /v1/rerank", "POST /v1/reranks", "POST /v1/audio/transcriptions", "POST /v1/audio/speech":
		default:
			w.WriteHeader(http.StatusNotFound)
			return
		}
		mux.ServeHTTP(w, r)
	})
}

// 先认证工作节点，再限定内部操作。新增转换不能自动获得对外调用入口。
func workerOperation(op string) bool {
	switch op {
	case "heartbeat", "load", "claim", "claim-set", "renew", "dispatch", "commit":
		return true
	}
	return false
}
