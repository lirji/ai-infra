package main

import (
	"go.opentelemetry.io/otel/codes"
	sdk "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
)

// 已经返回 200 的流式请求仍须保留失败终态，阶段与入口共享 Trace ID。
func TestStageFailureTrace(t *testing.T) {
	prev := tracer
	defer func() { tracer = prev }()
	rec := tracetest.NewSpanRecorder()
	tracer = sdk.NewTracerProvider(sdk.WithSpanProcessor(rec)).Tracer("test")
	root, parent := startRequest(t.Context(), "", "request")
	startStage(parent, "gateway.queue")(true)
	startStage(parent, "gateway.cache")(false)
	traceRoute(root, 12, 3, 5, 8)
	traceOutcome(root, "FAILED")
	finishRequest(root, 200, nil)
	spans := rec.Ended()
	if len(spans) != 3 || spans[0].Name() != "gateway.queue" || spans[1].Status().Code != codes.Error || spans[2].Status().Code != codes.Error {
		t.Fatal("阶段或终态丢失")
	}
	for _, child := range spans[:2] {
		if child.Parent().SpanID() != root.SpanContext().SpanID() || child.SpanContext().TraceID() != root.SpanContext().TraceID() {
			t.Fatal("链路中断")
		}
	}
}

type brokenStream struct{ *httptest.ResponseRecorder }

func (brokenStream) FlushError() error { return io.ErrClosedPipe }
func TestTrackedWriterFlushFailure(t *testing.T) {
	w := &trackedWriter{brokenStream{httptest.NewRecorder()}, 200}
	if http.NewResponseController(w).Flush() != io.ErrClosedPipe {
		t.Fatal("丢失流式中断")
	}
}
