# 索引代次隔离与一致性设计

[设计总览与记号](../CHUNKING_V9.md#数据流与身份) · [切换与回滚](MIGRATION.md) · [实施清单](IMPLEMENTATION.md) · 关联 C05、C10、C13–C19

**一个分区只有一个生效指针。** 文档版本描述业务修改，索引代次描述怎样解析和检索同一份原件。重建不产生业务版本，回切不能让已经删除、更新或撤权的旧内容恢复可见。

[第九批隔离联验](../results/chunking-v9-runtime.md)已核对分区目录、受理计数、审批、租约和连续增量。[第十二批](../results/chunking-v9-rebuild.md)在隔离环境实现受管源代到全新目标的后台重建。完整的 MySQL 运维操作账本与生产接管仍是设计目标。

[第十批](../results/chunking-v9-routing.md)已按请求和任务固定检索及写入目标，支持同模型空间的双代往返。

[第十五批](../results/chunking-v9-physical.md)已在隔离环境接入文档级受理互斥、删除事件与撤权、反向回放、逐件回收和冷恢复。已实现的 SQL 表及[停读处置](MIGRATION.md#未决受理与停读处置)以实际迁移与演练为准。下文保留设计时的模型用于核对差异。

## 1 现有边界和选择

| v8 入口 | v9 决策及代价 |
| --- | --- |
| [RedisDocumentRegistry](https://github.com/lirji/langchain4j-platform/blob/d03f4e9/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/RedisDocumentRegistry.java) 通过脚本提交版本，分页代号仅影响列表 | 保留 Redis 为线上可见性权威。受管分区使用独立目录及原子条件更新。查询角色无需获得任务库权限。代价是必须验证 Redis 持久性、分区热点、恢复和内存水位 |
| [IngestionJobStore](https://github.com/lirji/langchain4j-platform/blob/d03f4e9/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/IngestionJobStore.java) 按文档版本找正式任务，V12 有同内容并发守卫 | MySQL 继续拥有受理、租约、任务进度和审计。既有任务不重复创建。重建在独立作业表派生投影，不能触发上传去重、新建所有者、重发业务发布或重复计费 |
| [现有路由](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/knowledge-service/src/main/java/com/lrj/platform/knowledge/store) 按租户和维度取向量库 | 新增显式 `ReadView`、`WriteTarget`。同维不同权重不兼容。受管路径不得回落到旧 `forTenant(tenant,dimension)`。读取不能隐式创建集合 |
| [图谱来源](https://github.com/lirji/langchain4j-platform/blob/d03f4e9/knowledge-service/src/main/java/com/lrj/platform/knowledge/graph/GraphSourceId.java) 和旧索引 ID 不含代次 | 物理寻址、行键、过滤、来源、融合、缓存、删除、GC 全部传递 `P,G,A`。单独切 ES 别名不能发布多存储结果 |

`page-index-generation`、内容去重守卫的 `GENERATION`、处理版本、模型路由版本、任务 `revision` 都不作 `G`。不新增独立路由服务。复用 `DocumentRegistry` 外观，由受管实现一次选择完整视图，不允许某个旧 DAO 绕过视图直接读旧键。

### 不可变规格

`GenerationSpec` 按固定 schema 规范序列化，展开默认值、固定字段与集合顺序、区分空与缺失，保存可复算的 SHA-256 摘要 `F`。包括解析器和制品版本、OCR 引擎与语言包标识、可见性规则、抽取和分句规则、表格模板及阈值、切片策略与预算、增强策略和版本、Tokenizer 制品、嵌入提供方、不可变模型修订或权重摘要、查询与文档指令、向量维度、归一化及距离、ES 映射和分析器、图抽取规则、证据 schema、启用及必需的目标存储。动态并发、连接地址、密钥不入摘要。物理集合和对象前缀另存为 `G` 的不可变资源清单，禁止指向另一代资源。

单独计算 `embeddingSpaceId`，涵盖上述嵌入模型、分词器、指令、预处理、维度、归一化及距离。调用前核对部署提供的不可变制品身份，拒绝只有可变别名或只有维度的配置。读写端必须能按规格解析对应模型，防止用新模型查旧库。当前开发用两个同维、修订不同的可重复替身，禁止把替身摘要作为上线证据。

## 2 存储和迁移契约

### Redis 可见目录

受管路径建议一个分区一份独立 Hash，键如 `<project>rag:v9:{partitionKey}:catalog`。`partitionKey` 用服务端规范的无歧义编码生成，校验实际分区原值，避免大小写折叠、特殊字符和保留公共分区混淆。与 `rag:docs:*` 维护扫描隔离。下表是逻辑字段，不能将整个目录读成一个大 JSON。

| 字段 | 内容 |
| --- | --- |
| `route` | `activeG,epoch,gate,readBlocked,readFence,headSeq,runId,revision`。`gate` 可为 `BOOTSTRAP/OPEN/DRAINING/FROZEN/SUSPENDED`。只有生效指针决定线上代次。停读位独立于门状态，进入 SUSPENDED 时必置位，排空或切换不得自行解除 |
| `gen:G` | 规格摘要、资源清单摘要、允许的目标、状态、候选写栅栏号、构建轮次、连续追平水位、最近一次核对摘要 |
| `doc:D` | `DocumentInfo` 的业务字段、`R`、变更序号、LIVE 或 TOMBSTONE、可追溯来源标识。无原件访问 URL、无副本正文。`segmentCount` 在读时取当前匹配的投影 |
| `projection:G:D` | `V,R,A,F,segmentCount,requiredMask,verifiedMask,packRootDigest,appliedSeq,state`。仅 `READY` 且覆盖全部必需目标的匹配项能读 |
| `delta:S` | 变更类型 `UPSERT/DELETE`、`D,V,R`、来源标识、必要的分类及可见性变更版本、操作号。不能保存正文。变更序号按分区递增且可检查连续性 |
| `admit:op`、`writer:op`、`result:op` | 受理保留、当前写资格、已提交结果及指纹。资格带不可复用的令牌和服务端截止。结果覆盖未知提交的恢复窗口，不能靠租约过期推断提交失败 |

**提交点**。用有界 Lua 脚本读精确字段，先检查类型、长度、计数溢出、允许的状态迁移、期望纪元、路由、原文档快照和令牌。业务可见变更在最后一次多字段 `HSET` 一并落下，包括 `doc`、当前 `projection`、`route.headSeq`、`delta`、`result`。禁止写入后再做可能报错的业务校验，不能依赖脚本异常回滚。大整数采取十进制字符串及有界精确递增，超过实现安全范围停止。分页缓存失效用序号和纪元验证，禁止依赖另一次尽力删除。任何一次提交禁止全表扫描或远程 I/O。

租约令牌只比较服务器签发的当前值。另设按操作维护的受理计数、在途写计数和候选封存标记，随令牌签发或显式结清一起更新。未清理的 `writer` 必须检查服务端时钟和作用域。失效后仍占用计数，查清外部结果才可扣减，禁止靠计数下溢或过期推定已排空。清理过期字段有独立上限。目录禁止业务 TTL 和自动驱逐。分区点查和批量读只取所需字段，维护用有界游标、允许重复和空页。分区过热或占用超过核定预算时不接管该分区。Redis 不可用、目录缺失、主从切换后数据新鲜度不明或疑似恢复到旧备份时，受管实例拒绝继续服务，按[恢复程序](MIGRATION.md#灾备与清理)核对。只读副本、旧分页索引和任务表不得自行选主。

### 分区访问状态

接管范围由受控部署清单声明，所有角色加载相同的清单版本。清单先声明待接管，再建目录。已声明分区缺目录或规格不符即停止服务。兼容进程还须在旧路径入口检查接管标记，发现未识别的受管分区同样拒绝。目录恢复须先在入口和工作进程外部隔离。禁止以“查不到新键”推断为旧分区。

| `gate` | 普通查询 | 新受理与原正式任务 | 允许的下一步 |
| --- | --- | --- | --- |
| `BOOTSTRAP` | 仅经过核实且已隔离旧写入的兼容读 | 均暂停 | 完成首代核验后激活。中止须核实双侧删除和旧指针 |
| `OPEN` | 当前活动视图 | 可受理和提交 | 排空或停读 |
| `DRAINING` | 服从停读位 | 禁止新受理。仅停读位为假时允许已保留的原任务完成 | 排空后冻结，或核对原指针后撤销排空 |
| `FROZEN` | 服从停读位 | 均禁止 | 有效验收后切换，或核对原指针后撤销冻结 |
| `SUSPENDED` | 禁止 | 均禁止 | 保持停读进入排空，或当前代独立复验通过后批准恢复 |

删除与撤权始终优先。紧急停读同时撤销旧正式写资格，已发送请求逐一查证并结清。未发布任务保留输入与处置记录，不能按成功计数或自动改绑。普通 `reopen` 只解除排空或冻结，按停读位返回 `OPEN` 或 `SUSPENDED`。仅专用 `resume-read` 允许在 `SUSPENDED` 下核对活动代、纪元、修订、当前安全报告和批准后清除停读位。停读前的回执和读视图即使未换代也须失效，使用独立的单调 `readFence` 在停读时递增，绑定所有读视图、缓存和回执。不得因普通写入更新路由修订而使无关回执失效。

### MySQL 任务与审计

当前实现由 `database-migrations` 管理，`knowledge-ingestion` 的 V11/V12 是 Java 迁移，V13 给租户轮转表增加后台额度，V14 新增 `KNOWLEDGE_INGESTION_REQUEST_FENCE`。请求锁使用租户和请求摘要作为联合主键，内容指纹不符或已经撤销时拒绝。`knowledge-graph` V4 使用独立的 `RAG_GRAPH_GENERATION_EDGE`，仅登记绑定证据的边摘要。原图路径不能绕过受管校验。下面列出设计模型，不能直接据此建表或推断已部署版本。

| 表或增量 | 持久字段 | 键与查询 |
| --- | --- | --- |
| `KNOWLEDGE_INGESTION_JOB` 新增 | `target_generation,route_epoch,source_revision,profile_digest,admission_id`。既有 `PREPARATION_JSON` schema 2 绑定 `A` 和快照引用 | 沿用现有任务、幂等与文档版本守卫。增加按分区、目标代次、状态、任务号排空的索引。五项全空仅代表旧任务，受管新任务不可缺项 |
| `KNOWLEDGE_INDEX_GENERATION` | `partition,generation,spec_json,profile_digest,resources_json,observed_state,observed_epoch,revision,created_at,updated_at` | 主键 `(partition,generation)`。受控审计镜像，禁止根据 `observed_state` 决定线上读路由 |
| `KNOWLEDGE_INDEX_OPERATION` | `partition,op_id,run_id,request_key,fingerprint,kind,actor,from_g,to_g,expected_epoch,status,base_seq,applied_seq,scan_cursor,lease_owner,lease_until,fence,revision,report_ref,error_code,created_at,updated_at` | 主键 `(partition,op_id)`，唯一 `(partition,request_key)`，领取索引 `(status,lease_until,partition,op_id)`。接管、重建、排空、切换、删除、回切与回收意图均可查 |
| `KNOWLEDGE_INDEX_ITEM` | `partition,generation,document_id,version,source_revision,source_ref,source_digest,source_seq,kind,artifact_id,preparation_ref,sinks_json,manifest_ref,status,attempt,next_attempt_at,lease_owner,lease_until,fence,revision,error_code` | 主键 `(partition,generation,document_id,source_revision,kind)`，`kind` 区分生成、退役和清理。索引按 `(partition,generation,status,next_attempt_at)` 和 `(partition,generation,source_seq)`。回切需要原代已绑定的相同版本时只能复用它。清理项以版本化清单列出同一发布下各个孤立 A，逐目标收据按精确 ID 记录，清单变化须重新审批 |
| `KNOWLEDGE_INDEX_EVENT` | `partition,op_id,event_no,kind,actor,expected_epoch,observed_epoch,result_code,manifest_digest,occurred_at` | 追加式审计，主键 `(partition,op_id,event_no)`，按分区、发生时间、操作号查询。覆盖失租、拒绝、未知结果、接管和恢复 |
| `RAG_GRAPH_TRIPLE` 新增 | `index_generation,source_revision,artifact_id,chunk_ordinal`，沿用 `tenant_id,source_id` | 新代写入使用含代次和投影的 `GRAPH_ID`。按分区、代次、投影建清理索引，实体查询含代次前缀并验证执行计划。旧记录只由明确的旧读取逻辑识别 |

- 分区及文档 ID 保持现有长度与比较语义，迁移前检测排序规则冲突、大小写与索引字节上限。新内部 ID 推荐固定 32 位 ASCII，摘要 64 位 ASCII，序号、栅栏与修订为非负 BIGINT，时间为 UTC 毫秒精度，状态用稳定 code。大清单用受控对象引用，JSON 限长、带 schema。表、列写中文注释。Mapper XML 绑定所有定制 SQL，锁外做存储与授权调用。
- 目录中的受理保留只防止误排空，不授予写资格。正式任务或操作意图先以幂等键持久化，再做派生写入和可见性变更，再按 `revision,fence` 更新结果和审计。相同请求键不同指纹返回冲突。Redis 的提交成功、SQL 结果丢失时，按 `op_id` 和指纹回读 `result` 补记。相反情况不得凭 SQL 成功标记恢复可见性。未知期间保留准备结果，不并发再建第二份。
- 迁移测试覆盖空库、真实 V12 增量、部分 DDL 后重启、旧应用兼容读、重复执行、租户排序规则、唯一键争用和超时。DDL 失败保留现场，按迁移器操作规程前向修复。不得修改已应用版本、运行时建表或把删列当作代码回滚。

## 3 写协议与迟到写入

`WriteTarget(P,G,E,F,operationId,fence,purpose)` 不可变。`purpose` 只允许 `LIVE/BUILD/CATCH_UP/GC`。所有写入按 `P,D` 互斥更新可见快照，按 `P,G,D,R` 独立准备投影。对同一目录，先验证路由，再看文档、目标代次和操作令牌，最后执行条件变更。数据库采用固定锁序与短事务，检查受影响行数。

### 正式发布

1. 仅 `OPEN` 受理新上传。以服务端分区、主体和幂等键检查旧请求。新请求先向目录申请 `admit`，锁定 `G,E,F,R`，再创建已绑定目标的 JDBC 任务。受理数和令牌在同一脚本中更新。若去重返回既有任务，释放多余保留。受理后进程中断，必须按幂等键核对任务与对象，再回收孤立保留。不能让排空检查漏掉“已获许可，尚未落库”的任务。
2. 领取沿用全局和租户额度、数据库租约与修订号。写前向目录登记新栅栏，旧令牌不可续期或覆盖新令牌。SQL 领取和目录登记任一缺失都不可外写。目录写资格到期不得晚于已确认租约，提前扣除时钟误差和网络余量。租约续期先持久化，再延长资格。所有权不明暂停，不能靠读取一次旧状态继续。
3. 按任务已冻结的原件引用、大小和摘要读取，绑定 `A` 后才能写索引。校验来源、投影、模型、维度、版本和 `F`。`ObjectStorageIngestionPreparedStore` 继续保留 v8 格式读取隔离，旧 schema 或旧投影不能重标为 v9。`IngestionJob.withPreparation` 的不可替换规则不变。首次写与最终提交前复核原提交主体的当前写权，新文档按创建权限及当前部门规则判断，公共写校验 `public-ingest`。
4. 证据对象与每个派生目标逐批写，按稳定 ID 幂等重放。写入前后、切批、投影确认、注册表提交前核对栅栏和目标。ES 检查每个 bulk 子项和可查性，向量逐批核对 ID、条数、维度与有限值，图谱核对来源。必需目标包括规格中的向量、证据、启用的词法与参与回答的图谱。v8 `GRAPH` 可选的默认值不可直接沿用。只观察的图谱未就绪时整路从查询中禁用。授权创建仅在正式业务流程执行。
5. 只有派生投影校验通过后才进入 `REGISTRY`。检查 `activeG=G`、`epoch=E`、`OPEN` 或排空期间未停读且已获受理的正式令牌、预期旧版本和发布身份、未删除、必需位齐全。提交新版本并以同一变更序号写增量。已提交的相同操作先核对结果，不再写索引。同版本不同 `R` 或不同快照报冲突。最后标记任务 READY、释放受理保留、追加审计。`ingest/sync`、审核发布和人工重试都要走这一协议。
6. 响应丢失先查权威结果，若版本已被后续提交覆盖也按原操作号确认，不能靠“当前版本相同”判断。旧资格失效后仅能确认结果。未发布且获准重试的任务重新领取同一目标，禁止自动改绑到当前活动代。显式失败需要新一代处理时由受控流程建立新派生任务。

### 重建、删除与撤权

- **重建**。不可调用正式上传接口。以 `source_revision` 读取同一获准原件，复用解析与批处理代码，建立 `KNOWLEDGE_INDEX_ITEM`。提交候选只更新 `projection:G:D`，需同时满足目标处于授权的构建或追平状态、当前构建令牌有效、目录中的 `D,V,R` 仍相同且 LIVE。无权修改业务版本、`S`、当前指针、审核、同步游标和授权关系。源已被覆盖时把旧结果记 `SUPERSEDED`，追最新变更。第一次接管的冻结清单例外详见[迁移流程](MIGRATION.md)。
- **删除**。v8 `DocumentService.deleteExclusive` 经 `removeIfCurrent` 清理，`KnowledgeSyncService` 经 `retireVersion` 退役。v9 两路先校验身份、期望版本与上传时间，再原子写墓碑、删除序号、回执和待清理标识，立即停止所有代次读取。之后逐项撤销应移除的授权关系，清理全部活动、候选、退役投影及缓存。已逻辑删除但清理不全单独报警和重试，禁止清掉墓碑来补偿。相同 `D` 不能从版本 1 重生，重新导入用新身份，兼容入口不得绕过。
- **撤权**。文档共享和部门权限属于现有授权系统，不以索引重放模拟。查当前权限，拒绝旧回执，控制面暂停或撤销的命令不再领取。冻结窗口内仍必须处理撤权和删除。删除推进 `S` 会使此前验收失效并触发重新追平。授权变化不一定产生文档序号，验收和发送前必须独立在线复核。没有可靠授权证据时暂停涉权请求。
- **在途网络请求**。令牌不能收回已发送的数据包。不同尝试写不同 `A`，同快照重放只写相同内容。过期请求最多产生不可见孤立物，绝不能改变目录。授权等不能靠 `A` 隔离的外部写需要幂等请求、提交后核对和过期补偿。无法证明结果时阻断切换。旧代资源和 ID 永不复用，清理后延时复扫。

### 适配器契约

| 组件 | 必改读写与删除行为 |
| --- | --- |
| 向量 | `EmbeddingStoreRouter` 新增按目标读写的接口，适配 `ManagedEmbeddingStoreRouter`、`SingleEmbeddingStoreRouter` 及各 `CollectionManager`。Qdrant 为每个 `P,G` 分配独立集合，名字用登记过的安全标识，避免归一化碰撞。点 ID 由带长度的 `P,G,D,V,R,A,i` 稳定导出并核对 payload。共享物理表的后端需在检索前下推分区、代次及范围并保证精确删除，否则禁止接入 |
| ES | `EsSegmentDocument/EsSearchHit/EsGateway` 透传内部身份。按代次使用不可变具体索引，写前预置显式 keyword 和禁动态映射的来源对象。稳定 ID 含投影身份。查、删都限定具体索引、分区和代次，回收单个投影还需 `D,V,R,A`。别名仅供运维，不能切换在线请求 |
| 图谱 | `GraphSourceId` 新旧格式分开解析，`GraphIngestor` 同步生成稳定边 ID，`GraphStoreMapper.xml` 的起点、每跳、统计和删除均限定代次。每条边可还原到 `A,i`。推导关系只是检索线索，逐句引用必须回到可读原文。缺溯源或中间跳无权限不得参与遍历。保持 `GraphController` 在 ENFORCE 下的直接查询限制 |
| 词法与缓存 | `DocumentMirror`、`KeywordSearchService` 先按 `P,G` 选镜像，再按当前投影过滤。未重建的镜像不得兜底。模型向量缓存带 `embeddingSpaceId` 和分区边界。结果缓存如启用须包含全部分区视图、用户、文档范围、类别和证据模式并实时复权，v9 初版关闭。失效通知只加速淘汰 |
| 对象与清理 | 共用原件按发布身份和授权保留。准备物、证据包、清单按 `P,G,D,V,R,A` 隔离。`KnowledgeVersionGarbageCollector` 对受管分区走新清理任务，旧 `cleanedThrough` 和 `purgeVersion` 不得跨代使用。任何目标都禁止仅凭 docId、旧名称前缀或当前活动集合删除 |

## 4 请求读视图

1. `KnowledgeQueryService` 在首次查询时解析 `ReadView`。按服务端身份、开关、文档集合和类别确定分区，显式文档集合仅私有。每个分区一次固定 `(P,G,E,F,embeddingSpaceId,readFence)` 与可用来源。`linked` 的入口与第二跳、查询改写、并行任务及个性化重试共享同一视图，禁止客户端指定代次。受控影子查询使用单独执行上下文。
2. 公共与私有分区可分别处于不同代次。每个请求每个分区只能有一个代次。若模型空间不同，按分区独立生成查询向量，不能复用仅按查询字符串索引的向量。空间相同且数据策略允许才可共享计算。分数不可比时走分区内排序与 RRF，禁止直接取未经校准的跨模型余弦最大值。模型未装配或配置不符拒绝该视图。
3. 每路 `RetrievalRequest/Hit` 携带目标。验证返回的真实分区、`G,V,R,A,i` 和来源，先排除越界、未就绪和过期记录，再参与排名。对每个分区分批核对 `doc` 与 `projection`，不得因影子或禁用授权模式放松版本核对。缺失身份丢弃并计数，跨分区或代次串读视为严重故障，拒绝整次请求。
4. 融合键采用结构化 `(P,G,D,V,R,A,i)`，图关系附边标识独立保留。`WEIGHTED_MAX` 与 `RRF` 的组内去重和跨组融合都执行。正文与定位必须来自同一投影。按授权范围有界补取，送重排前过滤当前可读性。超时或拒绝不能转向另一代重试。
5. 读取证据和返回前复核 `route`、命中文档和可读性。遇到切换，丢弃全部旧候选，未产生外部回答时仅在剩余预算内允许重取一次。禁止混合旧私有结果与新公共结果。无完整视图时返回 503 `INDEX_VIEW_UNAVAILABLE`。对话按[逐句校验](EVIDENCE.md)再检查。`S` 的无关变动不要求所有在线查询重新执行。
6. 文档列表、详情、来源探测、质量评估和运营回查也走视图。分页游标绑定分区、纪元、版本水位和排序，变化后拒绝旧游标并重新分页。原始 `/rag/image-search` 和独立多模态存储不纳入文本切换，不得把其结果伪装成 v9 句级证据。

## 5 控制状态

| 当前 | 操作与后继 | 必要条件 |
| --- | --- | --- |
| 不存在 | 创建 → `CREATED` | 规格、资源配额、资源归属及操作幂等校验 |
| `CREATED` | 启动 → `BUILDING` | 独立目标、源清单、基准序号与日志保留已登记 |
| `BUILDING` | 核验 → `VALIDATING` | 全量扫描结束，无未分类漏项，必需目标可核对 |
| `VALIDATING` | 对照 → `SHADOW` | 连续水位覆盖目标，逐文档身份与派生清单匹配，无越界 |
| `SHADOW` | 切换 → `ACTIVE` | 通过迁移门槛并按预期纪元原子切换，原活动代同时转 `RETIRED`。首次接管需额外冻结验收 |
| `RETIRED` | 反向追平 → `VALIDATING` → `SHADOW` | 在回滚窗口、资源完整、重新授权追平，无旧写资格。原活动代仍在线 |
| `CREATED/BUILDING/VALIDATING/SHADOW` | 停止 → `FAILED` | 严重不一致、显式取消或不可恢复错误。可重试错误保留原状态和检查点。损坏的资源用新代重建 |
| `RETIRED/FAILED` | 清理 → `PURGING` → `PURGED` | 非活动、无引用、保留窗口结束、已批准回收。清理不全停在 `PURGING`。仅保留审计和不可重用的身份 |

`ROLLING_BACK` 和 `ROLLED_BACK` 是操作状态，回切后的读目标仍是 `ACTIVE`。禁止两个地方分别决定哪个代次生效。未封存的 BUILDING、VALIDATING、SHADOW 允许当前受控追平任务更新候选，任一更新使之前的核验摘要过期。封存后必须先显式解除封存并使旧批准失效，方可再次追平。活动代故障先将路由标为 `SUSPENDED`，不可把损坏活动代直接转成 `FAILED` 而继续默认查询。每次迁移同时检查前态、当前操作、纪元、路由修订号和写栅栏。重复同一操作返回原结果，其他非法跳转为 `INDEX_STATE_CONFLICT`。简单迁移表沿用现有 Java 状态机风格，状态更新散落在控制器、脚本调用者或调度任务中均不允许。
