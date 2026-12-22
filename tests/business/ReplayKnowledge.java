package com.lrj.platform.conversation.memory.profile;

import com.lrj.platform.audit.AuditLogger;
import com.lrj.platform.knowledge.*;
import com.lrj.platform.knowledge.controller.KnowledgeQueryController;
import com.lrj.platform.knowledge.hybrid.KeywordSearchService;
import com.lrj.platform.knowledge.hybrid.SimpleKeywordTokenizer;
import com.lrj.platform.knowledge.lifecycle.DocumentService;
import com.lrj.platform.knowledge.lifecycle.InMemoryDocumentRegistry;
import com.lrj.platform.protocol.knowledge.KnowledgeQueryReply;
import com.lrj.platform.protocol.knowledge.KnowledgeQueryRequest;
import com.lrj.platform.security.TenantContext;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import tools.jackson.databind.ObjectMapper;
import java.util.*;

/** 用知识服务实际的文档入库、关键词与向量混排实现。可见集合仅用于事后断言，不替服务过滤。 */
final class ReplayKnowledge implements AutoCloseable {
    private static final String CATEGORY = "nexus-demo";
    private final Map<String, String> allowed = new HashMap<>();
    private final String tenant;
    private final KnowledgeQueryService queries;
    private final KnowledgeQueryController controller;

    /** 新索引使用业务分词后再编码，查询也使用同一个编码器，文档原文和授权元数据保持不变。 */
    static final class TokenizedHash extends KnowledgeEmbeddingConfig.HashEmbeddingModel {
        private final SimpleKeywordTokenizer tokenizer = new SimpleKeywordTokenizer();
        @Override public dev.langchain4j.model.output.Response<List<dev.langchain4j.data.embedding.Embedding>>
        embedAll(List<TextSegment> segments) {
            return super.embedAll(segments.stream().map(row -> TextSegment.from(
                    String.join(" ", tokenizer.tokenize(row.text())))).toList());
        }
    }

    ReplayKnowledge(String tenant) {
        this.tenant = tenant;
        var store = new InMemoryEmbeddingStore<TextSegment>();
        var model = tenant.equals("demo-candidate") ? new TokenizedHash() : new KnowledgeEmbeddingConfig.HashEmbeddingModel();
        var mirror = new DocumentMirror();
        var splitter = new DocumentSplitterFactory("recursive", "chars", 300, 0, 0, "gpt-4.1",
                "recursive", 600, 0, 1, 95, 300, 0, model);
        var documents = new DocumentService(store, model, mirror, splitter,
                new InMemoryDocumentRegistry(), new AuditLogger(new ObjectMapper()));
        // 两个分区内故意设置同名文档。只看 displayName#index 无法识别串租户。
        try {
            ingestAs(tenant + "-other");
            String foreign = documents.upload("nexus-refund.md", "text/markdown",
                    "测试店的退款时限是99天。异租户专属条款。", CATEGORY).docId();
            ingestAs(tenant);
            String archived = documents.upload("nexus-archive.md", "text/markdown",
                    "测试店的退款时限是88天。旧版条款。", "archive").docId();
            for (var entry : new TreeMap<>(Map.of(
                    "refund", "测试店的退款时限是7天，原路退回。",
                    "shipping", "测试店发货城市说明。所有商品从杭州发货。",
                    "policy", "测试店换货凭证说明。换货需要提供发票。",
                    "hours", "测试店客服休息时间。客服每周日休息。",
                    "delivery", "测试店使用顺丰快递，配送进度以运单为准。",
                    "invoice", "电子发票可以在个人订单中下载。",
                    "payment", "支付失败后请核实银行卡状态。",
                    "address", "订单出库之前可以修改收件地址。")).entrySet()) {
                var name = "nexus-" + entry.getKey() + ".md";
                var id = documents.upload(name, "text/markdown", entry.getValue(), CATEGORY).docId();
                allowed.put(id, name);
            }
            if (allowed.size() != 8 || foreign.equals(archived) || allowed.containsKey(foreign)
                    || allowed.containsKey(archived)) throw new IllegalStateException("合成文档未正确隔离");
            // 离线哈希模型按空格切词，整句中文容易同分。中文二元词优先，保留向量补召。
            queries = new KnowledgeQueryService(store, model,
                    new KeywordSearchService(mirror, new SimpleKeywordTokenizer()), 5, 0.0, true, 8,
                    null, false, 0, 0.1, 1.0, 1.0);
            controller = new KnowledgeQueryController(queries, null);
            // 先在原分区确认干扰文档存在，再验证业务租户的限定查询不能读到它们。
            verifyPartition(tenant + "-other", CATEGORY, foreign);
            verifyPartition(tenant, "archive", archived);
            var restricted = lookup(new KnowledgeQueryRequest("退款时限", 8, 0.0, CATEGORY,
                    List.of(foreign, archived)));
            if (!restricted.hits().isEmpty()) throw new IllegalStateException("检索范围越界");
        } finally {
            TenantContext.clear();
        }
    }

    private static void ingestAs(String partition) {
        TenantContext.set(new TenantContext.Tenant(partition, "synthetic", Set.of("ingest")));
    }

    private void verifyPartition(String partition, String category, String id) {
        TenantContext.set(new TenantContext.Tenant(partition, "synthetic", Set.of("chat")));
        var hits = queries.query("退款时限", 8, 0.0, category).hits();
        if (hits.size() != 1 || !id.equals(hits.getFirst().docId())) {
            throw new IllegalStateException("干扰文档未在所属分区命中");
        }
    }

    KnowledgeQueryReply lookup(KnowledgeQueryRequest request) {
        var reply = Objects.requireNonNull(controller.query(request).getBody());
        if (!tenant.equals(reply.tenantId())) throw new IllegalStateException("检索租户错误");
        for (var hit : reply.hits()) {
            if (!allowed.containsKey(hit.docId()) || !allowed.get(hit.docId()).equals(hit.displayName())
                    || !CATEGORY.equals(hit.category()) || !"tenant".equals(hit.visibility())) {
                throw new IllegalStateException("检索命中未授权来源");
            }
        }
        return reply;
    }

    @Override public void close() { queries.close(); }
}
