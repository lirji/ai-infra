package main

import (
	"context"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdk "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"
)

// 测试默认只创建链路编号。运行时异步导出，队列满时不阻塞推理。
var tracer = sdk.NewTracerProvider().Tracer("nexus")

func initTracing() error {
	exporter, err := otlptracehttp.New(context.Background(), otlptracehttp.WithEndpoint("127.0.0.1:19116"),
		otlptracehttp.WithInsecure(), otlptracehttp.WithTimeout(time.Second), otlptracehttp.WithRetry(otlptracehttp.RetryConfig{Enabled: false}))
	if err != nil {
		return err
	}
	tracer = sdk.NewTracerProvider(
		sdk.WithResource(resource.NewSchemaless(attribute.String("service.name", "nexus-gateway"))),
		sdk.WithBatcher(exporter, sdk.WithMaxQueueSize(1024), sdk.WithBatchTimeout(time.Second)),
	).Tracer("nexus")
	return nil
}

// 只传播 traceparent，不采集请求头、正文、模型输出或渠道凭据。
func beginSpan(ctx context.Context, parent, name string, kind trace.SpanKind) (trace.Span, string) {
	prop := propagation.TraceContext{}
	if parentPattern.MatchString(parent) {
		ctx = prop.Extract(ctx, propagation.MapCarrier{"traceparent": parent})
	}
	ctx, span := tracer.Start(ctx, name, trace.WithSpanKind(kind))
	carrier := propagation.MapCarrier{}
	prop.Inject(ctx, carrier)
	return span, carrier["traceparent"]
}
func startRequest(ctx context.Context, incoming, rid string) (trace.Span, string) {
	span, parent := beginSpan(ctx, incoming, "gateway.request", trace.SpanKindServer)
	span.SetAttributes(attribute.String("request.id", rid))
	return span, parent
}
func startCall(parent, name string) (string, func(bool)) {
	span, header := beginSpan(context.Background(), parent, name, trace.SpanKindClient)
	return header, func(ok bool) {
		if !ok {
			span.SetStatus(codes.Error, "call failed")
		}
		span.End()
	}
}

// 队列和缓存属于网关内部阶段，沿用同一请求的父链路。
func startStage(parent, name string) func(bool) {
	span, _ := beginSpan(context.Background(), parent, name, trace.SpanKindInternal)
	return func(ok bool) {
		if !ok {
			span.SetStatus(codes.Error, "stage failed")
		}
		span.End()
	}
}
func traceRoute(span trace.Span, version int64, revision int, queue, admission int64) {
	span.SetAttributes(attribute.Int64("policy.version", version), attribute.Int("route.revision", revision), attribute.Int64("gateway.queue_ms", queue), attribute.Int64("gateway.admission_ms", admission))
}

// 流式响应已发 200 后仍可能中断，终态优先于 HTTP 成功。
func traceOutcome(span trace.Span, outcome string) {
	span.SetAttributes(attribute.String("gateway.outcome", outcome))
	if outcome != "SUCCEEDED" {
		span.SetStatus(codes.Error, "generation incomplete")
	}
}
func finishRequest(span trace.Span, status int, err error) {
	span.SetAttributes(attribute.Int("http.response.status_code", status))
	if err != nil || status >= 500 {
		span.SetStatus(codes.Error, "request failed")
	}
	span.End()
}
