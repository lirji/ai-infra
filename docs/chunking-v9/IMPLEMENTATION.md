# Chunking v9 实施清单

[技术设计](../CHUNKING_V9.md) · [逐句证据](EVIDENCE.md) · [复合键](KEYS.md) · [续表](TABLES.md) · [代次](GENERATIONS.md) · [演练](MIGRATION.md)

**当前接续点**　[第十七批实施方案](ACCEPTANCE_PLAN.md)和[详细设计](ACCEPTANCE_DESIGN.md)已编写，尚未开始本批实施。承接[第十六批实测](../results/chunking-v9-readiness.md)，先核对历史授权与组织执行身份，再做审批审计和企业盲测。保留 V9-18、默认 v8 和生产 HOLD。

**当前范围**　[首批实现](../results/chunking-v9.md)、[第二批证据联验](../results/chunking-v9-evidence.md)、[第三批表格复验](../results/chunking-v9-tables.md)、[第四批表区复验](../results/chunking-v9-boundaries.md)、[第五批网格复验](../results/chunking-v9-grids.md)、[第六批合并格复验](../results/chunking-v9-spans.md)、[第七批模板审批与任务绑定](../results/chunking-v9-templates.md)和[第八批逐句回执与严格摘录](../results/chunking-v9-stream.md)覆盖早期契约和算法。[第九批隔离联验](../results/chunking-v9-runtime.md)覆盖内部接口、异步发布和目录往返，生产切换保持 HOLD。本文列出目标，实时进度见 [Ai-Infra 的 CODEX_PROGRESS.md](../../CODEX_PROGRESS.md)。不要从文档中的建议测试名推断代码已经存在。

[第十批自动路由与接管预检](../results/chunking-v9-routing.md)推进 V9-10、11、13、17，覆盖已绑定的双目标、只读盘点和空目录保护。非空存量导入和可恢复重建仍需单独验收。

[第十一批 G0 候选登记](../results/chunking-v9-bootstrap.md)推进 V9-13。已接入维护审批摘要、失联续办、墓碑校验与隔离候选登记。历史删除、隐藏内容和当前权限仍需外部核验。V9-14 至 16 仍需构建器、影子验收与首次激活。

[第十二批后台重建](../results/chunking-v9-rebuild.md)推进 V9-14。受管源代可用专用 worker 重建同空间新目标，连续回放、失租保护和在线额度隔离已完成隔离演练。尚需补大规模分页、吞吐验收、首次 G0 激活与影子对照。

[第十三批影子对照](../results/chunking-v9-shadow.md)推进 V9-15。已覆盖私有双向量目标、原件逐项比对、脱敏回执、重建监控和离线混合授权反例。混合检索线上对照、真实样本和审批服务仍须独立验收。

[第十四批接管与回切](../results/chunking-v9-rollback.md)推进 V9-16、17。隔离驱动覆盖 G0 原件构建和首次发布、反向追平、冻结审批过期、停读复核、两次提交进程退出及清理保护。该批次的清理使用替身。

[第十五批物理往返与冷恢复](../results/chunking-v9-physical.md)补足 V9-14 至 17 的隔离验证。已接入非空反向回放、双路混排、逐跳证据图、停读续办、请求核销、物理清理及隔离恢复。大目录重建按窗口扫描，后台失败有退避。故障矩阵采用版本固定的用例和导出清单。第十六批已用 GPT 验证合成题，V9-18 仍等待企业样本、正式模型对照与目标硬件。上线前还需独立审批及不可篡改的审计、旧工作进程隔离、容量与全量灾备验收。

## 给下一模型的入口

> 获得下一轮实施指令后，先核对 [项目进度](../../CODEX_PROGRESS.md) 与[第十七批实施顺序](ACCEPTANCE_PLAN.md#实施顺序和并行分工)。先复现向量写后调岗、第二个 worker 接管的跨服务反例，再按[验收用例](ACCEPTANCE_DESIGN.md#验收用例)验证。平台、授权仓和 Ai-Infra 分别负责业务实现、授权决定及独立复核。GPT 可用于受控合成验证，企业资料外发和目标硬件仍需单独满足授权条件。保持常驻环境、生产保护和默认 v8。

建议逐个完成以下顺序。依赖允许分开开发，同一 checkout 内的 Maven 任务串行运行。每项先补期望与失败路径，生产代码和回归测试一起提交，未通过的项不进入依赖它的切换。不要为每项另建进度文件。

| 交付 | 涉及任务 | 退出依据 |
| --- | --- | --- |
| 精确引用 | 00–02、06、09–12、15、17 | 同句不同页、规则与例外、撤权、超限、伪引及严格 SSE 的原始请求和输出对照 |
| 复合业务键 | 00、02–03、05–06、15、17 | 声明键、推断键、定位回退、必需键失败及逐格恢复均有正反例 |
| 跨页续表 | 00、02–06、15、17 | 几何抽取、相邻表与断行三层独立验收，跨页字段保留两段真实出处 |
| 代次隔离 | 00–01、06–11、13–17 | 新旧任务、公共与私有、各存储读写及回收均有代次证明，未知提交有可查结果 |
| 迁移与回滚 | 07–11、13–18 | 首次接管、完整往返、增量断点、F01–F14 和恢复证据。隔离通过与生产放行分开 |

**代码路径缩写**。下列路径均在 Java 平台仓库，类名对应同名 `.java` 文件。新类型名为设计建议，实施时优先复用已有职责相同的类型。

| 缩写 | 基线目录 |
| --- | --- |
| K | [knowledge-service/src/main/java/com/lrj/platform/knowledge](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/knowledge-service/src/main/java/com/lrj/platform/knowledge) |
| T | [knowledge-service/src/test/java/com/lrj/platform/knowledge](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/knowledge-service/src/test/java/com/lrj/platform/knowledge) |
| C | [conversation-service/src/main/java/com/lrj/platform/conversation](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/conversation-service/src/main/java/com/lrj/platform/conversation) |
| P | [platform-protocol/src/main/java/com/lrj/platform/protocol/knowledge](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/platform-protocol/src/main/java/com/lrj/platform/protocol/knowledge) |
| M | [database-migrations/src/main](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/database-migrations/src/main) |
| X | [knowledge-service/src/main/resources/com/lrj/platform/knowledge](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/knowledge-service/src/main/resources/com/lrj/platform/knowledge) |

## V9-00 锁定基线和反例

1. 从 Ai-Infra 根目录核对两个仓库的分支、未提交工作、远端和各自约定。本机平台检出在 `../LLM/langchain4j-platform`，可用 `PLATFORM` 指定其他位置。比较当前 HEAD 与 `cd26031`、`d03f4e9` 的相关路径，若有新实现则按断言判断缺口，不重置工作区。正式实现使用独立任务分支。
2. 运行下列**现有**无模型检查。基线探针的完整方法见 [v8 复验](../results/chunking-v8.md#复验方法)，只在匹配其固定提交时执行，不取消版本保护。确认环境变量没有指向业务实例的集成测试地址。缺少所需平台依赖或工具链时记录具体模块，继续无依赖的测试和设计核对。

```bash
set -eu
PLATFORM="${PLATFORM:-../LLM/langchain4j-platform}"
git status -sb
git -C "$PLATFORM" status -sb
git -C "$PLATFORM" rev-parse HEAD
python3 -B tests/retrieval_evidence.py
(
  cd "$PLATFORM"
  mvn -B -pl knowledge-service,conversation-service -am \
    -Dtest=StructuredDocumentParsingTest,ParentChildSplitterTest,KnowledgeCommittedVersionTest,KnowledgeContextTest,HybridFusionServiceTest,PreparedIngestionRecoveryTest,RagPromptAugmenterTest,GroundingRulesTest \
    -Dsurefire.failIfNoSpecifiedTests=false test
)
```

3. 在 `T/lifecycle` 扩展 `DocumentParsingCorpus` 或新增 `ChunkingV9Fixtures`，用 POI、PDFBox 和受控 TSV 构造真实容器。为每个样本先写独立原文、位置、键、允许/禁止连接、期望授权与反例。每项保存稳定 ID、种子、原件摘要、标注版本和支持范围。位置与预期不得来自被测解析器。输出到测试目录，禁止提交企业原件或包含秘密的报告。
4. 先证明 v8 缺口。最低要求为重复句没有逐句位置、首列不能表达四维身份、PDF 无跨页表区结构、同维两模型不能用现有路由隔离、旧查询无法证明代次。保留 v8 正常行为测试，不用修改旧预期来制造通过。将[历史探针的输入生成器](../results/chunking-15a6068.md)和 v8 的代码还原断言移植为长期回归，固定种子 8537 与 4,000 例。新实现运行移植后的测试，保留历史探针的提交保护。

**验收**。记录基线提交、实际执行的测试类和计数，逐项区分失败、跳过、未支持和旧行为。`-Dsurefire.failIfNoSpecifiedTests=false` 只方便聚合依赖模块，必须检查目标模块实际产生的 Surefire 报告，不能接受 0 项通过。

## 第一阶段　无外部写入的契约和算法

### V9-01 固定规格和身份

- 依赖 00。在 `K/generation` 增加 `GenerationSpec`、`ReadView`、`WriteTarget` 和状态迁移规则。将 `DocumentSplitterFactory.processingConfiguration`、`IngestionPreparedConfig`、模型指令及解析配置映射为规范化规格。`KnowledgeRuntimeBoundaryConfig` 校验角色、模式与后端支持。未接管时保持旧装配。
- 用 `GenerationSpecTest`、`GenerationStateTest` 验证顺序不影响摘要，模板版本、同维模型修订、授权可见规则或查询指令变化使相应身份失效，地址与凭据不入摘要。非法状态、跨分区构造、保留公共 ID 冒用均失败。
- **完成条件**。同一查询可固定私有和公共两个视图，重建目标无法调用正式发布动作。此步只交付契约和测试，未支持模式应启动失败。

### V9-02 解析协议和范围传递

- 依赖 00。改 `K/lifecycle/ParsedDocument`、`ParsedDocumentCodec`、`ParsingProcessMain`、`ForkedDocumentParser`、`StructuredDocumentParser`、`SourceWindows`、`SourceProvenance`，新增 `SourceUnit/SourceRange/OriginPiece`。实现单元登记、变换回指、区间交集与按原件复原。结构单元、结果字节、深度、时间和内存限制在父子进程同时校验。
- 通过 `K/DocumentSplitterFactory`、`ParentChildSplitter`、`MarkdownHeaderSplitter`、`SemanticChunkingSplitter` 传递区间。`DocumentService` 与 `DefaultIngestionDocumentPreparer` 复用一套文档准备契约。受管生产继续关闭旧同步写入口。
- **完成条件**。扩展 `ParsedDocumentCodecTest`、`ForkedDocumentParserTest`、`KnowledgeProvenanceContractTest`，新增 `OriginMappingTest`。覆盖 v1/v2 读取、未知 schema、越界与错序范围、跨层重叠、重复句、CRLF、组合字符、表情、超长空白和代码还原。随机种子 8537 的 4,000 例继续通过。不可定位时有明确回退或拒绝原因。

### V9-03 表区与业务键

- 依赖 02。依次实现 `TableRegion`、原表头路径及源列号、受控模板绑定、`KeyPlanner`、全表验证和 `LOCATOR`。改 `StructuredDocumentSplitter.table/tableChunk`，将固定第 0 列替换为有序键列集合。切原字段后转义，保留单位和分片偏移，单行和整文预算共享。
- 先做有结构输入，再对接 PDF。测试 `TableRegionTest`、`BusinessKeyPlanTest`、`TableFragmentRoundTripTest`。执行[三行报价和 24 行笛卡尔积](KEYS.md#4-固定反例)，加入重复价、空键、前导零、模板冲突、被隐藏键、超宽表、超长键、同名列、多表和候选上限。
- **完成条件**。同时报告自动采用、定位、复核、误选与覆盖。所有长值片可回到正确的行列和单位，重复字段不多计覆盖。`OBSERVE` 与关闭模式切片相同。

### V9-04 页内几何

- 依赖 02。改 `StructuredDocumentParser.pdf`、`PdfPageOcr`、`TesseractOcrEngine` 和解析协议，新增 `PdfTableDetector`。先验证裁剪与旋转，再构建字词、行、阅读栏、网格和非表正文范围。合成 TSV 测试不调用 OCR 引擎。
- **完成条件**。`PdfLayoutTest`、`PdfPageOcrTest`、`TesseractOcrEngineTest` 覆盖坐标变换、同字不同栏、原生与 OCR 重叠、越界框、无表页、低置信金额、无框表和密集字形超限。无法证明表区时原页内容仍完整可追。

### V9-05 相邻表和断行

- 依赖 03、04。在 `K/lifecycle` 引入 `TableContinuationResolver`，在页内表区形成后、全表最终选键前执行。实现否决条件、特征计分、双向最佳、首表复核和单独的断行判断。把决定、原因与范围交给覆盖检查。
- **完成条件**。`TableContinuationTest`、`TableRowRecoveryTest` 和 `StructuredIngestionTest` 对照[续表样本](TABLES.md#可复验样本)。补测 65/80 分两组可达的临界特征组合、并列、列差阈值两侧、空页、新章节、跨页空首列、冲突币种及复核后重新分表。分别检查应接边、误接边和物理单元还原。

### V9-06 父文与证据包

- 依赖 01、02、05。在 `K/lifecycle` 实现分句、`ChunkPlan`、`ParentPlan`、`EvidencePack` 与渲染账本。`joinParents` 记录来源数组，跨窗口限制条件进入必需集合。`IngestionModelWork` 和 `IngestionBatcher` 统计实际输入与元数据。`LlmContextualEnricher` 只改检索文本，`GraphIngestor` 只读获准原文。
- **完成条件**。`SentenceSpanTest`、`RequiredEvidenceGroupTest`、`EvidencePackCodecTest` 覆盖两页同句、重复标题、编号小数、跨页一行、被拆成三片的句子、部分重叠、表格键和单位、伪造前缀、无映射、包大小临界值。只命中主规则时仍能得到例外及其自身定位，必需集合放不下时整组不可用。

## 第二阶段　受管持久化与读写

### V9-07 数据库扩展与任务兼容

- 依赖 01。核对 `M/resources/db/migration/knowledge-ingestion`、`knowledge-graph` 及 `M/java/com/lrj/platform/migrations/SchemaMigrationRunner` 当前末版。落实[表、字段与索引](GENERATIONS.md#mysql-任务与审计)，同步 `K/ingest/job/IngestionJob`、`IngestionPreparation`、`mapper/IngestionJobStoreRow`、`JdbcIngestionJobStore`、`InMemoryIngestionJobStore` 和 `X/ingest/job/mapper/IngestionJobStoreMapper.xml`。新操作和派生工作项有独立 Mapper 及 XML。
- **完成条件**。新增 `GenerationMigrationTest` 和 `IndexOperationStoreTest`，复跑 `SchemaMigrationRunnerTest`、`JdbcIngestionJobStoreTest`、`JdbcIngestionContentDedupTest`。真实临时 MySQL 验证 V12 升级、旧空列、索引长度和执行计划、同键争用、领取与失租。H2 只计功能检查。DDL 有问题先保持旧读写，未验收不得启用新写。

### V9-08 目录、路由与增量原语

- 依赖 01、07。扩展 `K/lifecycle/DocumentRegistry` 的受管实现和选择器，先做内存合同测试，再实现 `RedisDocumentRegistry` 对应的目录脚本。拆分正式提交、候选登记、墓碑、令牌、增量、排空、激活与结果查询，统一状态迁移表。同步 `RedisDocumentPageIndex`、维护扫描及 `DocumentInfo` 投影。旧键与新键空间隔离。
- **完成条件**。`GenerationCatalogContractTest` 同时驱动内存和真实隔离 Redis。验证同版本不同发布、迟到提交、令牌轮换、超时未知、墓碑禁止复活、空游标页、并发激活、同代停读与恢复后旧票据失效、删除使核验失效、分页纪元漂移、分区特殊字符。重启后同操作回执不重复，缺目录时受管读取失败。旧 `RegistryDeleteGuardTest`、`RegistryGcRedisIntegrationTest` 继续执行。

### V9-09 快照、证据对象与多存储适配器

- 依赖 06–08。先改 `PreparedIngestionDocument`、`ObjectStorageIngestionPreparedStore`、`IngestionPreparedConfig` 和证据读写器。绑定唯一准备结果，写前核对所有归属字段。保持原件、准备和证据权限隔离，显式声明新增受限读取能力。再按以下顺序提交可独立验证的适配器。
- **向量**。`K/KnowledgeEmbeddingConfig`、`K/store` 和 `K/search/VectorRetrievalSource` 改为按规格选择模型和目标，分离读与建集合。测试不同代次的集合、同维换模、共享过滤、不支持后端、错误分区和精确删除。
- **词法**。`K/es` 全链更新文档、命中、批写、查询、删除与真实 mapping。`DocumentMirror` 与 `hybrid/KeywordSearchService` 按代次分区。测试索引多版本、单项失败、旧记录、不可用镜像和迟到刷新。
- **图**。`K/graph/GraphSourceId`、`GraphIngestor`、`GraphSearchService`、各 `GraphStore`、`X/graph/mapper/GraphStoreMapper.xml` 和 `GraphRetrievalSource` 增加代次来源与每跳过滤。测试旧图隔离、跨代中间节点、无权限跳点和按投影清理。
- **完成条件**。`ProjectionStoreContractTest`、`EvidenceObjectAccessTest`、`StructuredProvenanceEsTest`、`JdbcGraphStoreTest`、`PreparedIngestionPersistenceTest` 均检查真实对象或明确标记替身。真实 Qdrant、ES、JDBC、S3 测试必须区分“写入返回成功”和“按条件读回正确”。证据账号读取原件、任务快照和列桶均被拒绝。

### V9-10 正式入库、删除与回收保护

- 依赖 08、09。改 `K/ingest/job/IngestionSubmissionService`、`IngestionJobWorker`、`IngestionJobStateMachine`、`IngestionReconciler`、`DefaultIngestionDocumentPreparer`、`DefaultIngestionSinkProcessor` 和 `KnowledgeVersionGarbageCollector`。入口受理先固定目标，所有权和授权检查到最终目录提交。同步 `DocumentService.deleteExclusive`、`ingest/sync/KnowledgeSyncService`、`operations/KnowledgePublicationService` 和 `DocumentShareController` 的退役、发布与复权路径。
- **完成条件**。`GenerationLiveWriteTest`、`GenerationDeletionTest` 覆盖受理中断、先写后撤权、源退役、管理删除、同名重传、旧快照、重复发布、旧任务伪装当前任务、GC 与回切竞争。复跑 `KnowledgeHttpSyncPipelineTest`、`KnowledgeOperationsPipelineTest`、`PreparedIngestionRecoveryTest`、`IngestionAdmissionTest` 和 `DocumentVersionCommitTest`。失败不得推进业务版本或清理别人的投影。

### V9-11 检索视图与协议

- 依赖 08–10。先在 P 的 `KnowledgeQueryRequest`、`KnowledgeQueryReply` 增加可选字段和类型化证据结构，旧构造器、旧 JSON、`KnowledgeHit.text` 和公开 `sourceMetadata` 语义不变。再改 `K/KnowledgeQueryService`、`search/RetrievalRequest`、`RetrievalHit`、`ParallelRetrievalExecutor`、`HybridFusionService` 和 `controller/KnowledgeQueryController`。将读视图传到底层与两跳，先检查投影，再融合授权重排。按[协议草案](EVIDENCE.md#4-协议草案)实现展开、短期回执、内部复核接口与角色边界。
- **完成条件**。`GenerationReadViewTest`、`EvidenceQueryContractTest`、`EvidenceReceiptTest` 覆盖同名同 ID 的公私分区、同维不同向量空间、限定范围、两跳、版本和权限、缓存回填、伪造来源、错误活动代与输出前切换。验证 `KnowledgeRoleRequestFilter` 和 `edge-gateway/src/main/resources/application.yml` 不把内部接口暴露给用户。复跑 `KnowledgeCommittedVersionTest`、`PublicKbQueryTest`、`HybridFusionServiceTest` 和 `KnowledgeGraphCommittedVersionTest`。

### V9-12 对话和引用闭环

- 依赖 06、11。按[证据契约](EVIDENCE.md)改 C 的 `HttpKnowledgeClient`、`RagPromptAugmenter.RagContext`、`grounding/GroundingRules`、`LlmGroundingChecker`、`ConversationController`、`StreamingConversationController`、`routing/QueryRouterService` 和 `RoutedReply`。统一引用清单、回执复核、输出脱敏、记忆提交和异常处理。核对 `Assistant`、`StreamingAssistant`、历史压缩与影子生成入口。`TaggedSourceContentInjector` 是另一条路径，不能用其测试代替主查询。
- **完成条件**。扩展 `RagPromptAugmenterTest`、`GroundingRulesTest`、`QueryRouterServiceTest`，新增 `SentenceCitationPipelineTest`。假模型收到的提示词、核对清单、同步响应、SSE 帧和持久化记忆逐一断言。覆盖最后一步撤权、过期票据、输出删改、假拒答夹叙事实、同名重复句、缺失例外、非严格旧客户端和超限。严格模式失败时正文帧、错误记忆及影子副本均为零。

## 第三阶段　控制面与演练

### V9-13 首次接管工具

- 依赖 07–12。新增 `K/generation` 下的操作服务和 `deploy/knowledge-generation` 本地入口，按[动作表](MIGRATION.md#1-控制面和职责)先实现 `inventory/status/bootstrap`、幂等、只读预检、审计和停止条件。复用 `IngestionJobStore.findByDocumentVersion`，同时校验原件、发布状态和摘要。原件缺失的旧入口单列。对齐 `deploy/docker-compose.knowledge-split.yml` 和 `deploy/docker-compose.knowledge-production.yml` 所需角色配置，默认禁用。
- **完成条件**。`LegacyBootstrapTest` 覆盖漏登记原件、隐藏旧内容、历史删除不明、工作进程未排空、重复接管和首次冻结期间删除。`--dry-run` 无持久写入。先用测试投影器验证冻结清单和待接管 G0 的登记，不改业务版本或授权。真实初次激活留到 V9-16，禁止在控制命令内另造简化的切换逻辑。

### V9-14 重建和增量追平

- 依赖 13。新增 `GenerationBuildService`、`ProjectionWorker` 和 `ChangeReplay`，落实 `create/build/resume/catch-up/cancel`。复用原有准备和批写实现，派生工作项不能走正式发布。复用现有全局与租户准入机制，为在线任务留出容量，独立受限执行器，任务落库后才交接。通过已有 worker 驱动，不增加独立业务定时服务。
- **完成条件**。`ProjectionResumeTest`、`GenerationCatchUpTest` 覆盖分页中断、并发删除与覆盖、序号洞、乱序、进程重启、取消、租约、速率不足和重复回放。核对源代不变，非活动投影无业务发布副作用。用测试夹具预置受管 G0 执行演练剧本 1–3，真实接管和无预置全程在 V9-16、V9-17 验证。

### V9-15 影子对照与观测

- 依赖 12、14。平台实现 `validate/shadow`，只对固定、获准、可比的清单采集双视图。增加[低基数指标和报告](MIGRATION.md#观测与放行)，追踪与业务回执对齐。Ai-Infra 在 `scripts/retrieval_evidence.py` 与 `tests/retrieval_evidence.py` 的现有命中级协议之外加入独立的范围与代次评测入口，保持私有样本的公共命中拒绝规则。新增混合样本必须有显式分区授权集。不要修改现有成功样本来掩盖失败。
- **完成条件**。`GenerationComparisonTest` 和拟新增 `tests/chunking_v9.py` 用独立期望验证错误页、错键、跨代混读、虚假满分、空集、只降级、缺失授权和超时。输出只含脱敏汇总和受控证据引用。回执摘要与未决项不能由影子样本自动批准。

### V9-16 正向切换、回切与清理

- 依赖 15。把首次接管接入 14、15 的实际构建和验收链路。实现 `drain/freeze/reopen/unseal/activate/rollback`、`suspend/resume-read`、反向追平、`purge-plan/purge`，按[条件切换协议](MIGRATION.md#4-切换和回切)保留唯一提交点。检查未决受理、目标写资格、当前清单、审批失效、读者和清理归属。重启从回执恢复，不能重新发布。
- **完成条件**。`GenerationCutoverTest`、`GenerationRollbackTest`、`GenerationGcTest` 执行往返 4–8。纪元 7→8→9，水位 103→107，最终只保留最新可见业务版本。确认两个方向的未知提交、冻结后删除、回切目标缺原件、恢复后迟到旧写、误删当前代均有保护。停读演练必须证明普通重新开放、切换和旧授权均不能代替复核恢复。

### V9-17 集成故障与交付

- 依赖 16。平台新增隔离演练驱动及故障注入测试。只允许测试配置注册故障点，不添加线上故障管理 API。按[矩阵](MIGRATION.md#故障注入矩阵)逐个执行 F01–F14，至少一次强制结束独立测试进程并从已保存的检查点恢复。真实 MySQL、Redis、S3、Qdrant、ES、图谱和 IAM 分项记录，故障替身只证明自身路径。
- **完成条件**。从隔离备份恢复、往返、重启、拒绝、正例、资源复扫与审计对账全部有结果。发布前更新平台 `docs/对话与检索/可靠入库接入.md`、`知识库文档支持范围.md`、接口示例和 Compose 影响，Ai-Infra 追加实际复验记录。保留前后提交和失败修复证据。任何真实组件跳过的验收项保持未完成。

### V9-18 真实资源验收

- 下一轮按[第十七批输入清单](ACCEPTANCE_PLAN.md#真实验收前的输入)核对来源、审批与模型许可，沿用[真实验收输入](READINESS_PLAN.md#开始真实验收前需要的输入)。按[验收矩阵](READINESS_DESIGN.md#验收矩阵)区分合成、真实组件、真实组织与企业目标环境的结果。隔离补测不能抵扣真实资源验收，放行前核实[证据与放行](READINESS_DESIGN.md#证据与放行)中的范围和失效条件。

- 依赖 17 与对应资源授权。冻结企业样本、授权和独立标注，在完全相同的业务版本上分组对照旧策略、结构切片、父文展开与语义策略。逐项评估 OCR、金额、例外、引用、真实模型质量、存储增长、冷/热性能、并发重建、租约与费用。测量真实恢复目标和安全余量。
- **完成条件**。业务、权限和运维责任人核对[放行要求](MIGRATION.md#观测与放行)。证据不齐继续 `HOLD`。即使验收通过，实际部署、正式切换、历史清理也分别需要授权。

## 验证命令和接续规则

### 当前可运行的验证

以下命令按改动范围执行。第一组在 Java 平台根目录，第二组在 Ai-Infra 根目录。完整测试前核对本机依赖、临时资源的隔离与原有仓库要求。仅对实际运行的模块报告通过。

```bash
mvn -B -pl knowledge-service,conversation-service,edge-gateway,database-migrations -am test
```

```bash
mvn -B -q package
python3 -B tests/retrieval_evidence.py
python3 -B tests/architecture.py
```

- 运行 `bash deploy/test-v9-migration.sh` 后在 Ai-Infra 执行 `scripts/verify-v9-drill --require-current ../LLM/langchain4j-platform/knowledge-service/target`。目录必须属于同一次独立构建。当前第 6 版需核对 24 组导出与 100 条故障用例映射，包括原部门恢复、并发幂等和身份边界。仅重放历史快照时省略 `--require-current`。单跑脚本自测或存储子集不能替代全集。
- 平台聚合回归沿用 `mvn -B test`。若改动 API，验证旧 JSON 与严格客户端双向兼容，并更新平台示例。Ai-Infra 实际修改评测或监控时执行 `scripts/ci`。有其他仓库必检项时照常执行。v8 探针、历史技能反例与新契约测试分开统计。
- 真实 ES 的 `StructuredProvenanceEsTest` 需专用 `KDP_ES_TEST_URL`。`PreparedIngestionPersistenceTest` 未指定 `MP_INGEST_TEST_DB_URL` 或 `PREPARED_IT_S3_ENDPOINT` 时可能走本地替代路径。使用平台 `deploy/test-ingestion-prepared.py` 前先核对其临时库、对象范围与清理行为。不得用现有业务资源试故障。记录实际运行的数据库类型、实例归属、条件跳过项和资源清理结果，不记录凭据。
- 拟新增的 `Generation*Test`、`tests/chunking_v9.py` 与 `deploy/knowledge-generation` 等入口应随所属任务提供帮助、错误码、最小合成输入及无写入预检。它们在基线不存在。新增测试必须进入各自 CI 的非计费路径，真实组件测试另设显式隔离前提。任何测试跳过都要区分“无环境”和“作用域外”。

### 每次提交前

1. 先看本任务的实际差异、旧接口兼容、角色和 Compose 影响。验证失败要保留复现和修复证据，重新验证变动路径。同一工作树不要并行执行多个 Maven 编译。
2. 在根进度记录中更新当前任务号、两个仓库的实际提交、通过与跳过、首个未完成步骤、阻塞项。若存在外部副作用，记录受控操作号与查询方法，恢复前先查结果。进度记录中不要复制环境变量值。
3. 失败时关闭未发布的新路径或保留现行安全视图。已接管分区不得通过旧程序读写逃避目录核验。影响数据可见性的中断按[迁移手册](MIGRATION.md)处理，代码回退与业务回切各自核验。
4. 最终报告分开给出实现、离线正确性、真实组件、模型质量和生产发布状态。关联基线测试不能代替新代码验收，本文中的任务编号也不构成发布批准。
