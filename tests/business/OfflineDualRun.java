package com.lrj.platform.conversation.memory.profile;

import com.lrj.platform.conversation.*;
import com.lrj.platform.conversation.cache.*;
import com.lrj.platform.conversation.grounding.NoopGroundingChecker;
import com.lrj.platform.conversation.guardrail.ConversationGuardrail;
import com.lrj.platform.conversation.history.NoopHistoryAwareQueryCompressor;
import com.lrj.platform.conversation.prompt.ResolvedAssistantStyle;
import com.lrj.platform.eval.*;
import com.lrj.platform.eval.retrieval.*;
import com.lrj.platform.gateway.*;
import com.lrj.platform.protocol.eval.*;
import com.lrj.platform.protocol.knowledge.*;
import com.lrj.platform.security.TenantContext;
import com.lrj.platform.security.WorkspaceLedger;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.memory.chat.MessageWindowChatMemory;
import dev.langchain4j.service.AiServices;
import org.slf4j.MDC;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.web.client.RestTemplate;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.file.*;
import java.util.*;

/** 用生产控制器与评测器跑合成用例。只在随机回环端口提供入口，不装载业务账号或外部数据源。 */
public final class OfflineDualRun {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String DOC = "nexus-customer-source.md";

    /** 只捕获实际计量监听器对本租户事件列表的追加，不建立 Redis 连接。 */
    private static final class JournalSink extends StringRedisTemplate {
        final String key;
        final List<WorkspaceLedger.Event> events = new ArrayList<>();

        JournalSink(String tenant) {
            key = WorkspaceLedger.prefix(tenant) + "events";
        }

        @Override public <T> T execute(RedisScript<T> script, List<String> keys, Object... args) {
            if (script != WorkspaceLedger.APPEND || !keys.equals(List.of(key))) {
                throw new IllegalStateException("账本租户或操作不匹配");
            }
            events.add(JSON.readValue((String) args[0], WorkspaceLedger.Event.class));
            return script.getResultType().cast(1L);
        }
    }

    /** 每一组独立设置项目、租户、对话记忆和检索范围。 */
    private static final class Target implements AutoCloseable {
        final String tenant;
        final HttpServer server;
        final JournalSink sink;
        final ConversationController chat;
        final KnowledgeHit guide;

        Target(String group, int project, int port, String text) throws IOException {
            tenant = "demo-" + group;
            sink = new JournalSink(tenant);
            guide = new KnowledgeHit("chunk", 1.0, "guide", DOC, "nexus-demo", "0", text, "demo", "tenant");
            var props = new GatewayClientProperties();
            props.setNexusBaseUrl("http://127.0.0.1:" + port + "/v1");
            props.setNexusBindings(Files.writeString(Path.of(group + ".tsv"),
                    tenant + "\t" + project + "\ttest-" + group + "\tchat-default\n").toAbsolutePath().toString());
            props.setNexusPinnedModel("gpt-4.1");
            props.setNexusMaxOutput(128);
            var journal = new UsageJournal(sink, JSON, Optional.empty());
            var factory = new GatewayChatModelFactory(props, List.of(journal),
                    () -> TenantContext.current().tenantId(), Map::of);
            var assistant = AiServices.builder(Assistant.class).chatModel(factory.buildDeterministic())
                    .chatMemoryProvider(id -> MessageWindowChatMemory.withMaxMessages(8)).build();
            var rag = new RagPromptAugmenter(this::lookup, true, 5, 0.0, "", 4000,
                    RagPromptAugmenter.Policy.STRICT_CITATION);
            chat = new ConversationController(assistant, rag,
                    new SemanticCache(new HashSemanticCacheEmbedder(), new InMemorySemanticCacheStore(100), false, 0.95),
                    new ConversationGuardrail(false, "block", false), new NoopHistoryAwareQueryCompressor(),
                    new NoopGroundingChecker(), new ResolvedAssistantStyle("中文", "简洁", "cite", ""),
                    (request, reply) -> {});
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 8);
            server.createContext("/chat", this::handle);
            server.createContext("/rag/query", this::handle);
            server.start();
        }

        KnowledgeQueryReply lookup(KnowledgeQueryRequest request) {
            var visible = tenant.equals(TenantContext.current().tenantId()) && "nexus-demo".equals(request.category());
            return new KnowledgeQueryReply(request.query(), tenant, visible ? List.of(guide) : List.of());
        }

        void handle(HttpExchange exchange) throws IOException {
            try (exchange) {
                TenantContext.set(new TenantContext.Tenant(tenant, "synthetic", Set.of("chat")));
                String trace = UUID.randomUUID().toString();
                MDC.put("workspaceTrace", trace);
                var body = exchange.getRequestBody();
                Object result;
                if (exchange.getRequestURI().getPath().equals("/chat")) {
                    var input = JSON.readTree(body);
                    result = chat.chat(exchange.getRequestURI().getQuery(), Map.of(
                            "message", input.path("message").asString(), "category", input.path("category").asString()));
                    exchange.getResponseHeaders().add("X-Workspace-Trace", trace);
                } else {
                    result = lookup(JSON.readValue(body, KnowledgeQueryRequest.class));
                }
                byte[] reply = JSON.writeValueAsBytes(result);
                exchange.getResponseHeaders().add("Content-Type", "application/json;charset=UTF-8");
                exchange.sendResponseHeaders(200, reply.length);
                exchange.getResponseBody().write(reply);
            } finally {
                TenantContext.clear();
                MDC.remove("workspaceTrace");
            }
        }

        String url() { return "http://127.0.0.1:" + server.getAddress().getPort(); }
        @Override public void close() { server.stop(0); }
    }

    /** 目标与报告目录均在当前临时进程内确定，不接收外部端点。 */
    public static void main(String[] args) throws IOException {
        int port = Integer.parseInt(args[0]);
        Path fixtures = Path.of(args[1]);
        var guide = Files.readString(fixtures.resolve(DOC));
        var input = JSON.readValue(fixtures.resolve("nexus-retrieval.json").toFile(), RetrievalRunRequest.class);
        var props = new EvalProperties();
        var rest = new RestTemplate();
        var runner = new EvalDualRunner(new EvalRunner(rest, props), new EvalSuiteLoader(JSON, props),
                new EvalSnapshotLoader(JSON, props), props);
        var client = new HttpRetrievalClient(rest, props);
        var retrieval = new RetrievalEvaluator(client);
        try (var oracle = new Target("oracle", 11, port, guide);
             var candidate = new Target("candidate", 12, port, guide)) {
            var report = runner.run(new EvalDualRunRequest("nexus-customer", candidate.url(), oracle.url(),
                    null, 1, 0.0, 0.0, 1.0));
            // Java 的 live 只表示两个 HTTP 目标都被调用。导出时强制标记为沙箱。
            ObjectNode output = JSON.valueToTree(report);
            output.put("mode", "sandbox");
            JSON.writeValue(Path.of("report.json").toFile(), output);
            for (var entry : Map.of("oracle", oracle, "candidate", candidate).entrySet()) {
                var target = entry.getValue();
                // 另查未发布类目，确认检索客户端不会沿用上一轮的可见结果。
                if (!client.retrieve(target.url(), "退款", 3, "private").isEmpty()) {
                    throw new IllegalStateException("不可见来源泄漏");
                }
                var directory = Files.createDirectory(Path.of(entry.getKey()));
                JSON.writeValue(directory.resolve("events.json").toFile(), target.sink.events);
                for (int k : List.of(3, 5, 8)) {
                    var summary = retrieval.evaluate(input.cases(), k, input.category(), target.url());
                    JSON.writeValue(directory.resolve("retrieval-" + k + ".json").toFile(), summary);
                }
            }
        }
    }
}
