package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestClassifiedRoutes(t *testing.T) {
	mux := http.NewServeMux()
	for _, path := range []string{"GET /v1/batches/{id}", "GET /v1/export", "POST /v1/models", "POST /v1/reranks"} {
		mux.HandleFunc(path, func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path == "/v1/batches/123" && r.PathValue("id") != "123" {
				t.Fatal("丢失批次号")
			}
			w.WriteHeader(204)
		})
	}
	handler := classifiedRoutes(mux)
	for _, tc := range []struct {
		verb, path string
		status     int
	}{
		{"GET", "/v1/batches/123", 204}, {"GET", "/v1/export", 404}, {"POST", "/v1/models", 404},
		{"POST", "/v1/reranks", 204}, {"DELETE", "/v1/batches/123", 405},
	} {
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, httptest.NewRequest(tc.verb, tc.path, nil))
		if w.Code != tc.status {
			t.Fatal(tc, w.Code)
		}
	}
	if workerOperation("export") || !workerOperation("claim-set") {
		t.Fatal("工作节点操作分类")
	}
}
