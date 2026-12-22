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
        final ReplayKnowledge knowledge;

        Target(String group, int project, int port) throws IOException {
            tenant = "demo-" + group;
            sink = new JournalSink(tenant);
            knowledge = new ReplayKnowledge(tenant);
            var props = new GatewayClientProperties();
            props.setNexusBaseUrl("http://127.0.0.1:" + port + "/v1");
            props.setNexusBindings(Files.writeString(Path.of(group + ".tsv"),
                    tenant + "\t" + project + "\ttest-" + group + "\tchat-default\n").toAbsolutePath().toString());
            props.setNexusPinnedModel("gpt-4.1");
            props.setNexusMaxOutput(128);
            if (group.equals("candidate")) props.setNexusContextWindow(8192);
            var journal = new UsageJournal(sink, JSON, Optional.empty());
            var factory = new GatewayChatModelFactory(props, List.of(journal),
                    () -> TenantContext.current().tenantId(), Map::of);
            var assistant = AiServices.builder(Assistant.class).chatModel(factory.buildDeterministic())
                    .chatMemoryProvider(id -> MessageWindowChatMemory.withMaxMessages(8)).build();
            var rag = new RagPromptAugmenter(knowledge::lookup, true, 5, 0.0, "", 4000,
                    RagPromptAugmenter.Policy.STRICT_CITATION);
            if (group.equals("candidate")) ReplayBudget.configure(rag);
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

        void handle(HttpExchange exchange) throws IOException {
            try (exchange) {
                TenantContext.set(new TenantContext.Tenant(tenant, "synthetic", Set.of("chat")));
                String trace = UUID.randomUUID().toString();
                MDC.put("workspaceTrace", trace);
                var body = exchange.getRequestBody();
                Object result;
                if (exchange.getRequestURI().getPath().equals("/chat")) {
                    var input = JSON.readTree(body);
                    result = chat.chat(trace, Map.of(
                            "message", input.path("message").asString(), "category", input.path("category").asString()));
                    exchange.getResponseHeaders().add("X-Workspace-Trace", trace);
                } else {
                    result = knowledge.lookup(JSON.readValue(body, KnowledgeQueryRequest.class));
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

        @Override public void close() {
            server.stop(0);
            knowledge.close();
        }
    }

    /** 每个目标独占 JVM、索引和临时目录。父进程关闭输入管道后停止接收请求并导出计量。 */
    private static void serve(String group, int port) throws IOException {
        int project = switch (group) {
            case "oracle" -> 11;
            case "candidate" -> 12;
            default -> throw new IllegalArgumentException("回放组无效");
        };
        var target = new Target(group, project, port);
        try (target) {
            Files.writeString(Path.of("port.tmp"), Integer.toString(target.server.getAddress().getPort()));
            Files.move(Path.of("port.tmp"), Path.of("ready"), StandardCopyOption.ATOMIC_MOVE);
            System.in.read();
        }
        JSON.writeValue(Path.of("events.json").toFile(), target.sink.events);
    }

    /** 地址只允许是脚本创建的本机临时端口。 */
    private static String url(Path group) throws IOException {
        return "http://127.0.0.1:" + Integer.parseInt(Files.readString(group.resolve("ready")));
    }

    /** 评测进程只经 HTTP 访问两组业务，沿用客服套件的问题和评分规则。 */
    public static void main(String[] args) throws IOException {
        if (args.length == 2) {
            serve(args[0], Integer.parseInt(args[1]));
            return;
        }
        var input = JSON.readValue(Path.of(args[0], "nexus-retrieval.json").toFile(), RetrievalRunRequest.class);
        var cases = input.cases().stream().map(row -> new RetrievalCase(row.id(), row.question(),
                List.of("nexus-" + row.id() + ".md#0"))).toList();
        var props = new EvalProperties();
        var rest = new RestTemplate();
        var runner = new EvalDualRunner(new EvalRunner(rest, props), new EvalSuiteLoader(JSON, props),
                new EvalSnapshotLoader(JSON, props), props);
        var client = new HttpRetrievalClient(rest, props);
        var retrieval = new RetrievalEvaluator(client);
        // 第一轮完整保留冷启动。后续交换调用顺序，单题使用独立会话，避免历史回答影响计量。
        int rounds = "paired".equals(System.getenv("NEXUS_REPLAY_ORDER")) ? 7 : 1;
        for (int round = 0; round < rounds; round++) {
            boolean reverse = round % 2 == 1;
            var report = runner.run(new EvalDualRunRequest("nexus-customer", url(Path.of(reverse ? "oracle" : "candidate")),
                    url(Path.of(reverse ? "candidate" : "oracle")), null, 1, 0.0, 0.0, 1.0));
            ObjectNode output = JSON.valueToTree(report);
            output.put("mode", "sandbox");
            if (reverse) {
                var gate = (ObjectNode) output.path("gate");
                var baseline = gate.path("candidate");
                gate.set("candidate", gate.path("oracle"));
                gate.set("oracle", baseline);
            }
            JSON.writeValue(Path.of("report-" + round + ".json").toFile(), output);
        }
        for (var directory : List.of(Path.of("oracle"), Path.of("candidate"))) {
            var endpoint = url(directory);
            if (!client.retrieve(endpoint, "退款", 3, "private").isEmpty()) {
                throw new IllegalStateException("不可见来源泄漏");
            }
            for (int k : List.of(3, 5, 8)) {
                var summary = retrieval.evaluate(cases, k, input.category(), endpoint);
                JSON.writeValue(directory.resolve("retrieval-" + k + ".json").toFile(), summary);
            }
        }
    }
}
