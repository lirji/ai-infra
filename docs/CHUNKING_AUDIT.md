# 知识库切片调查与对照方法

以下问题按 v7 基线记录，已验证的改动见 [v8 实施及复验](results/chunking-v8.md)。后续工作见 [v9 技术设计](CHUNKING_V9.md)和[实施清单](chunking-v9/IMPLEMENTATION.md)。

2026-12-28 · [系统性重构方案](CHUNKING_REFACTOR.md) · [Java 合成样本与复验命令](results/chunking-15a6068.md) · [关联平台源码基线](https://github.com/lirji/langchain4j-platform/tree/15a606820c1d8fcd05e46b53880d7d89985b5661/knowledge-service/src/main/java/com/lrj/platform/knowledge)

**两轮调查结论**　v7 在普通文本、代码、表格和引用链路上都有可复现的边界问题。建议暂缓全库重建。以下事项均待处理，本文记录的是修复前基线。复验用合成文件和本地 Java 类，未使用真实模型、线上数据或生产权限。

## 结论

[策略工厂](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/DocumentSplitterFactory.java#L49-L132) 默认 `recursive`，`chars` 模式窗口 300、重叠 50，另有 `markdown-header`、`parent-child`、`semantic` 和 Token 计量。[应用配置](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/resources/application.yml#L52-L114) 中结构入口默认每文档最多 20,000 片，处理版本为 `knowledge-structured-v7`。这些是代码缺省值，实际环境允许覆盖。

[结构解析器](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentParser.java#L46-L80) 先产生文本、页、表格和代码块。[结构切分器](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentSplitter.java#L29-L76) 对每块单独切分，表格和代码走专用分支，普通块再调用选定策略。纯正文入口直接调用策略工厂。**文件类型影响解析，块类型影响切分，检索路径决定上下文能否真正返回。** 三处需要分别验证。

- **P0** 影响内容完整性、隔离、入库可用性或核心能力。在启用相应能力前解决。
- **P1** 影响引用精度、大文档稳定性或恢复一致性。在放量前用标注样本、真实组件或故障注入验证。
- **P2** 扩展与调优。在建立质量和开销基线后按业务价值选择。

## 优先处理的复现

下表均为组件实测。对应[复验样例](results/chunking-15a6068.md#java-复验样例)会打印观察值。场景中“纯正文”指 JSON 请求使用的切片方法，未经过 HTTP 或完整入库流程。

| 编号 | 输入与实际结果 | 风险与修复验收 |
| --- | --- | --- |
| C01 · P0 编码 | 299 个 x、一个 😀、500 个 y。普通正文和结构化正文各 3 片，均有 2 片无法严格编码为 UTF-8 | 切点落入代理对。切点和重叠起点都需对齐原文。字符及 Token 模式逐片严格编码，去除重叠后原文往返一致 |
| C02 · P0 空白片 | 围栏代码 287 个 x 后接空行和下一标题，代码块共 301 字符，空白尾片触发 `text cannot be null or blank`。4,000 组偏向长空白的代码块中 598 组出现此异常，3,402 组满足所测断言 | 回退切点或保留空白偏移，代码逐字重组。补连续长空白、缩进、CRLF 和组合字符。样本刻意强化边界，不能推算生产故障率 |
| C03 · P0 片数 | 用 C01 输入，设置 `maxChunks=1`。纯正文工厂返回 3 片，结构入口拒绝 | 统一整文片数及单片校验，超过上限不进入最终增强和写入。下游另有 Token 和字节上限，不能据此宣称纯正文无任何限制 |
| C04 · P0 隐藏内容 | 真正生成的 XLSX 中，隐藏列、隐藏工作表的标记都进入切片。只有隐藏表收到隐藏告警，可见表只有表头假设告警 | 导入前确定可见范围。用不同标记追查正文、父块、增强窗口、索引、图谱和查询，确保排除内容不出现。未验证生产数据泄漏 |
| C05 · P0 分区冲突 | 人工构造公共向量与私有 ES 同键 `D#v1#0`。两种融合策略均返回一条公共正文，归属却为 `shared=false` | 合并键纳入分区，禁止跨分区贡献分数或互换身份。对调来源顺序复验。正常同步文档 ID 包含租户，该反例未证明实际越权 |
| C06 · P0 上下文 | Markdown 标题、规则、例外、管道表格形成 4 个独立父块，表格仍为普通文本。DOCX 三段得到 3 个父块，原生 PDF 两页得到 2 个父块 | 同章节短段先聚合，表格单独识别。跨页续段保留两页位置，下一章不得误并。另见 C10，父块存在仍需验证展开 |
| C07 · P1 表格长行 | CSV 中 A001 加 840 字说明，4 片长度为 8、300、300、270。首片只有键列，后两片缺 A001 | 每个字段片都携带业务键、列名和单位。仅键片不独立检索，重复上下文不计入数据覆盖。复测复合键及空首列 |
| C08 · P1 行号 | 94 行 TXT 拆出 3 片，三片均标为 1–94 行 | 用原始偏移回算每片范围。检查重叠区、同句重复和跨行切点，不能用全文第一次匹配定位 |
| C09 · P1 同名引用 | 不同 docId、相同文件名和序号直接交给 `TaggedSourceContentInjector`，第二条被去重 | 按真实身份去重，短引用单独映射。需验证同名不同文档都保留、同父子块只展开一次。仅在直接调用该组件时复现 |

可从以下源码定位上述分支。行号均指向固定提交。

- C01–C03　[同步入口分流](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/DocumentService.java#L297-L309)、[片段预算与提交](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentSplitter.java#L144-L188)。代码硬切已处理部分代理对边界，普通递归结果仍可能直接通过长度检查。
- C04、C07　[工作簿遍历](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentParser.java#L183-L208)、[行列分组和超长单元格](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentSplitter.java#L79-L140)。当前隐藏行和表会告警，未见隐藏列判断。超长单元格再次分段时重复表头，未逐片重复键值。
- C05　[融合键](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/search/Segments.java#L16-L28)、[WEIGHTED_MAX 与 RRF](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/search/HybridFusionService.java#L26-L123)、[融合后的版本与权限过滤](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/KnowledgeQueryService.java#L443-L450)。
- C06、C08、C09　[逐块切分和来源继承](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentSplitter.java#L29-L76)、[父块信息生成](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/ParentChildSplitter.java#L52-L72)、[注入器的文件名去重](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/TaggedSourceContentInjector.java#L39-L90)。

## 主查询的父块去向

**C10 · P0，源码确认。** 第一轮提出 ES 路径疑问，第二轮沿 `POST /rag/query` 的主查询核对了三条路径。

1. [向量](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/search/VectorRetrievalSource.java#L130-L138)和[内存关键词](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/search/InMemoryKeywordRetrievalSource.java#L70-L79)取片段原文和公开元数据。[ES](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/search/EsKeywordRetrievalSource.java#L90-L101)从存储字段恢复原文并过滤元数据。
2. [白名单](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/SourceProvenance.java#L11-L33)不传递 `parent_id` 或 `parent_text`。[控制器](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/controller/KnowledgeQueryController.java#L68-L89)将命中的 `text` 映射到查询响应。此路径未见按父块取回正文的步骤。注入器单测通过不能证明该路径会展开父块。
3. 建议保留受控的内部父块引用，授权和版本校验后按需批量取回。逐路测试单一子块命中、同父多子、父块缺失、预算不足、权限撤销和缓存命中。以实际交给回答环节的上下文及引用位置验收，不能仅检查父块 ID 是否存在。

## 入库、恢复和可观测性风险

以下行号相对[基线 Java 根包](https://github.com/lirji/langchain4j-platform/tree/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge)。除 C11 预算预检外，表中故障后果仍需实验确认。已有保护一并保留。

| 编号 | 源码依据与适用条件 | 解决方案与待验证项 |
| --- | --- | --- |
| C11 · P1 增强预算 | `ingest/LlmContextualEnricher:52–57`、`ingest/job/IngestionModelWork:68–75`。启用增强且默认每文档上限为 128 时，独立调用预检 128 通过、129 拒绝 | 明确可选增强与必需增强的行为。为最终嵌入预留调用和 Token，覆盖 127、128、129 及模型故障，不能先花费再静默截断 |
| C12 · P1 图谱事实 | `graph/GraphIngestor:65–76` 调用抽取器时读取片段文本。增强前缀可能混入事实 | 使用 `SourceProvenance.sourceText`。添加只出现在生成前缀中的虚构事实，图谱、引用和回答依据均不得采信 |
| C13 · P1 取消和成本 | `ingest/job/IngestionModelWork:42–51,89–99` 逐窗口或逐片检查，`IngestionJobWorker:190–201` 的权威检查含 `store.find`。结构切片长循环内缺少同等的中止检查 | 处理 2 万片时实测存储读取次数、堆峰值、队列延迟、失租停止时延。高频本地中止检查与有界权威复核分开，批次写入和提交前强校验 |
| C14 · P1 排队撤权 | `ingest/job/IngestionSubmissionService:181–190,226–250` 在提交和手动重试检查编辑权。`DefaultIngestionSinkProcessor:65–122` 有版本和租约检查，自动执行期间撤权的效果待测 | 用原主体复核首次写与版本切换权限。注入排队撤权、授权不可用、租约过期、迟到提交和成功响应丢失。拒绝后旧版本按当前授权读取 |
| C15 · P1 同维换模 | `ingest/job/ObjectStorageIngestionPreparedStore:90–146` 核对绑定快照和来源身份，`DefaultIngestionSinkProcessor:101–107` 以租户和维度路由向量存储 | 固定模型、分词器、配置及索引代次，演练同维不同模型和旧任务重试。验证查询向量和索引匹配，旧快照不进入新代次 |
| C16 · P1 无版本命中 | `KnowledgeQueryService:519–546` 中缺 docId 或 version 的候选直接通过当前版本筛选，后续仍有权限过滤 | 明确非文档例外，隔离缺版本的受控文档。模拟删除失败、迁移残留及旧缓存，确认过期内容不可见 |
| C17 · P1 分批写入 | `lifecycle/DocumentService:329–369`、`ingest/job/DefaultIngestionSinkProcessor:65–136` 已有条件提交、绑定快照重放或补偿机制 | 逐个中断向量、ES、图谱、授权和注册表写入，验证重启、覆盖、删除与旧任务恢复。提交结果未知先查证，失败不得删除其他任务数据 |
| C18 · P1 指标口径 | `observability/ChunkMetrics:52–91`、`ingest/job/DefaultIngestionDocumentPreparer:117–138` 在最终嵌入、写入前记录分块指标 | 分离准备、写入、可见文档数量。注入最终嵌入失败和重复重试，验证成功数量不虚增。监控碎块、超限、回退、父文冗余字节与实际策略 |
| C19 · P1 语义与预算 | `SemanticChunkingSplitter:106–172,221–235`、`ingest/job/IngestionBatcher:31–78` 已有回退与模型输入检查。切片和批处理分词器可独立配置 | 覆盖无标点、相等距离、短句合并、任务前缀、模型超时、无效向量及取消。验证实际策略和最终输入大小，资源耗尽不能借回退继续无界处理 |

## 分类型的后续验证

详见[按内容分派策略](CHUNKING_REFACTOR.md#按内容分派策略)。在小样本通过后再比较 P2 方案。PDF 重点测续表、双栏阅读顺序和 OCR 重叠，DOCX 与 Markdown 测标题层级、列表和表格，工作簿测多行表头、单位、公式缓存和隐藏区域，PPT/PPTX 测标题与表格绑定及隐藏页，旧格式保留结构降级告警。源码语法树、JSON/XML 文件路径和日志事件切分属于候选扩展。

## 离线对照

先按[技能说明](AGENT_SKILLS.md)准备环境。在 Ai-Infra 根目录分别运行以下命令。第一、三项是故意构造的反例，预期退出 1。第二项为正例，预期退出 0。退出 2 表示输入无效。

```bash
scripts/agent-skills run document-fidelity < .agents/skills/document-fidelity/references/chunking.json
scripts/agent-skills run rag-evidence-evaluation < .agents/skills/rag-evidence-evaluation/references/example.json
scripts/agent-skills run knowledge-permission-audit < .agents/skills/knowledge-permission-audit/references/example.json
```

- 保真反例的 `exactRate=1`，但 `boundaryPassRate=0`。三个告警分别是 `split_context`、`anchor_lost` 和 `line_range`。实际复验时只在确认检索展开同一父块后才填写 `parent`。
- 检索正例的 `evidenceRecall3`、`evidenceMRR`、`citationPrecision` 均为 1。该工具按私有语料核验。转换查询响应时，将 `visibility=tenant/public` 明确映射为 `shared=false/true` 并移除原字段，缺失或未知归属单列复核。不能剔除越界命中后再计分。
- 撤权反例在第二次观测发现 `stale_grant`，`verifiedRevocations=0`。线上另测有权、无权、撤权、跨租户和授权服务故障，不能把超时当成拒绝。

以上命令校验样本与检查器。Java 边界实验请运行[复验附录](results/chunking-15a6068.md#运行方法)。真实业务评测需冻结文件、问题、权限、标注和模型版本，按格式分别比较[检索证据、文档定位与性能](AI_APPLICATION_INTEGRATION.md#检索证据文档定位与性能复查)。真实召回收益、线上故障率和目标硬件容量仍未知。
