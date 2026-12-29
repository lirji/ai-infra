# Chunking v9 第十七批详细设计

[实施顺序](ACCEPTANCE_PLAN.md#实施顺序和并行分工) · [历史核对](#历史登记与访问隔离) · [组织授权](#组织授权接口) · [发布与恢复](#任务绑定与发布) · [审批](#审批与独立审计) · [企业评测](#企业盲测与模型调用) · [用例](#验收用例)

**本文保留第十七批增量设计，已交付范围见[实施与联验](../results/chunking-v9-integration.md)。** 以 [第十六批结果](../results/chunking-v9-readiness.md) 为起点，保留[既有代次协议](GENERATIONS.md)和[原始验收要求](READINESS_DESIGN.md#验收矩阵)。下文标为拟增的 API、表、开关和测试尚未上线。`R1.1` 等编号与实施方案一致。不能据此开启生产开关。

首轮联验后的开发入口见 [I01 正式权限核销](#iam-next) 和 [I08 企业盲测](#blind-next)。原接口提案与已提交代码的差异在各节列明，按[续批顺序](ACCEPTANCE_PLAN.md#next)实施。

## 一条记录如何核对

以合成私有租户 `unit`、文档 `a_manual`、版本 1 为例。提交者 Alice，原部门 `sales`。部门成员 Bob 能读，Carol 无权，来自另一租户的主体必须被拒绝。测试另外安排一个只有临时直接授权的读者，撤权后无其他继承路径。相同名称的历史租户 `unit_a` 与文档 `manual` 会生成相同旧键，单列为碰撞反例，不能混入正例的可用分区。

| 问题 | 负责给出证据的一方 | 核对依据 |
| --- | --- | --- |
| 受理时是谁、文件属于谁 | 独立原件登记和历史成员来源 | 原始租户、文档、业务版本、来源修订、原件摘要、提交时间及当时的身份映射 |
| 当前能否执行 | 授权服务及权威组织来源 | 主体状态、成员代际和版本、部门原值、获准能力、来源时效、绑定及本次决定 |
| 当前谁能查看或编辑 | 文档关系存储和知识读路径 | 直接关系、有效权限、隔离状态、当前业务版本与活动投影 |
| 这次写入是否生效 | 写入目标及其回执 | 操作号、预期版本、受影响对象、实际水位和结果。任务状态只反映已记录的进度 |
| 结果是否可信 | 独立登记保管人和复核进程 | 三仓制品、样本与策略版本、运行号、原始明细、复算结果及有效签认 |

### R0.1 批次和时效

拟增 `v9-integration-input/1` 清单。冻结时生成 `runId`，固定环境、分区引用、来源、三仓提交、制品清单摘要、关系 schema、策略修订、测试驱动版本、样本与准入范围。每个来源登记 `sourceRef, snapshotRef, asOf, through, count, digest, approvedUntil`。输出只记录不可反查的受控引用。真实记录的可见范围、留存期限和访问审计沿用所属系统。

- 每个库有自己的水位。MySQL 任务修订、组织事件序号、关系读取令牌和代次序号不能相互比大小。独立保管方确定业务截止点，分别出具完整快照或连续增量。用映射记录各自截至该点的覆盖证明。授权令牌按提供方一致性接口校验，禁止当整数排序。
- 组织事件按来源、环境、租户和分区核对连续序号。只承认已应用且无缺口的前缀，记录每个来源的最新成功观察时间和未决事件。服务端检查数据新鲜度、时钟偏差及允许的撤权窗口，阈值由权限负责人冻结。没有权威水位或无法满足窗口时，受保护动作停止。
- 截止后发生的撤权、离职、删除优先于快照。开始访问、每次发布和最终复核重新检查。变化会使受影响的观测和成对实验失效，保留旧运行记录，新批次重新取证。观察者没有独立数据权限时不扩大采集范围。
- 文件传输对原始字节计算小写 SHA-256。计划、候选等结构化摘要沿用各自已有编码，禁止对 JSON 重新排版后假定文件摘要不变。登记摘要从独立保管渠道取得，文件与同目录附带的摘要不能独立证明来源。

## 历史登记与访问隔离

### R1.1 只读导入

[现有工具](../../scripts/v9_history.py)固定登记摘要和 `cutoff`，按行号关联观测，按资源类型和完整旧键分组。`VERIFIED` 仅表示输入满足离线规则。现有一行只能描述一个资源，不能表示所有业务版本、所有直接关系、删除时间及目录新鲜度。不要把多个版本折叠成最后一次成功。

拟在 Ai-Infra 增加 `scripts/v9_history_import.py` 及同名测试。原值核对在获准的数据区内完成，Ai-Infra 只接收脱敏汇总与受控引用，核对器没有生产数据库写权。按以下五份记录导入，先检查来源清单，再产生兼容的核对输入和独立明细。

| 数据集 | 唯一标识 | 关键字段和核对内容 |
| --- | --- | --- |
| 历史原始登记 | 来源、原记录号、有效区间 | 原始租户、资源类型、局部 ID、原所有者和部门、版本、原件摘要。检查重复、区间重叠及未登记对象 |
| 任务与文档 | 租户、任务号，另按文档和业务版本关联 | 创建或覆盖、受理时间、原件与准备快照、当前绑定、已写阶段、正式登记、删除凭据、未决操作 |
| 组织与身份 | 来源、租户、主体、成员代际、有效区间 | 签发方、登录主体、治理主体、成员版本、部门变更、在职或停用状态。按受理时点与当前时点分别计算 |
| IAM 直接关系 | 资源类型、原始资源键、关系、主体类型和 ID、主体关系 | owner、home_dept、兼容 parent_space、viewer、公共关系及部门树。记录完整分页和一致性证明，分开保留直接授权与继承来源 |
| 预期与实际访问 | 探针号、目标版本、阶段、动作 | 独立期望、执行主体、观测时间、实际判定、错误种类、返回版本及是否泄露内容。拒绝与依赖不可用分别记录 |

1. 对每个导出先验总数、页序、摘要和重复主键。跨页构建全量索引，再按键合并，保留没有对应登记的任务、关系和墓碑。分页期间快照漂移时作废该源导出。每个来源的原始行数必须等于已关联、孤立和无效行数之和，多对多连接不得放大分母。
2. 按 [KnowledgeResourceIds](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/authz/KnowledgeResourceIds.java) 的 `tenant + "_" + localId` 重算旧键。租户内含下划线的历史值参与碰撞分析，不能送进新建路径。精确比较时不修剪、不折叠。大小写折叠、Unicode 组合形式、尾空格和历史库排序等价只用来扩大疑似冲突组。用户主体还要查发行方与 `sub` 映射，不能给原关系中的用户 ID 私自补租户前缀。
3. 按文档版本逐项核对原件和当时身份。覆盖操作按当时编辑权复核，不能把覆盖人的当前部门改写成文档原归属。删除后仍有新命中、残留读路径、重复 owner、成员代际冲突、部门循环或孤立父节点均单列，任何不明项阻断整组。
4. 对能唯一映射的当前资源建立 `row` 到原始版本明细的受控映射。再调用现有 `audit` 核对。已删除对象走墓碑和不可达断言，不能虚构 owner 或允许探针。部门和空间按类型核对关系，不能套用文档读写断言。原始对象集合等于通过、待核、隔离三组不相交并集，孤立观测另计。
5. 当前命令每文件最多 32 MiB，登记行和探针分别最多 100,000，同组最多 2,000 个资源或探针，另受技能输入字节上限约束。先全局分组再分片，同一组和撤权前后不可拆开。超限时输出未核组、原始计数及原因，不能抽掉记录后报成功。

**现有核对命令的合成登记示例**。下列登记只演示一个资源。`results.position` 从 1 开始，依次应为 ALLOW、ALLOW、DENY、DENY、ALLOW、DENY。临时读者的撤权只在隔离环境执行。真实环境使用获准的历史前后观测，不为测试临时授予或撤销真实权限。

```json
{
  "cutoff": "sample-01",
  "rows": [
    {"row": 1, "kind": "document", "tenant": "unit", "localId": "a_manual", "owner": "Alice", "department": "sales"}
  ],
  "probes": [
    {"subject":"Alice","tenant":"unit","ownerTenant":"unit","document":"a_manual","action":"read","expected":true},
    {"subject":"Bob","tenant":"unit","ownerTenant":"unit","document":"a_manual","action":"read","expected":true},
    {"subject":"Carol","tenant":"unit","ownerTenant":"unit","document":"a_manual","action":"read","expected":false},
    {"subject":"Carol","tenant":"neighbor","ownerTenant":"unit","document":"a_manual","action":"read","expected":false},
    {"subject":"Dan","tenant":"unit","ownerTenant":"unit","document":"a_manual","action":"read","expected":true},
    {"subject":"Dan","tenant":"unit","ownerTenant":"unit","document":"a_manual","action":"read","expected":false,"afterRevoke":true}
  ]
}
```

观测沿用 [Evidence](../../scripts/v9_history.py) 的 `registryDigest, cutoff, rows, results`，示例观测行的 `legacyKey` 为 `unit_a_manual`，任务与 IAM 的所有者均为 Alice、部门均为 `sales`，`settled=true` 需由任务及外写回执共同证明。单有 Bob 的允许结果不能证明他是部门成员，另查其成员关系及实际授权路径。

### R1.2 隔离必须可验证

由权限和业务负责人批准排除范围，平台把决定登记到受管目录。拟增加按分区、文档和版本限定的拒绝记录，包含分组摘要、原因、策略修订、处置单号和生效序号。未知版本、同键多归属或无法证明全路径覆盖时停读并停止相关写入，必要时扩大至整个受影响分区。核对器只列建议，无权执行决定。

- 知识服务在检索结果返回、证据展开与回验、原件下载、分享、版本重放、重试、同步及发布前检查。缓存键带隔离修订，旧回执和旧缓存不能绕过。失效时提升读栅栏，长连接下一次输出前重新验证。拒绝结果不得包含标题、片段、下载链接或他人任务信息。
- 分别从旧入口、正常查询、已建立会话和后台接管路径验证，先证明对照对象可达，再证明隔离对象不可达。已有直连或已签发下载能力无法撤回时，停止相关入口并等失效证明，不能只依靠查询过滤。
- 原键、授权或登记若需修正，另行审批，保留差异和精确对象范围。重跑整组及邻租户用例，独立复核后才能解除隔离。历史报告不覆盖，不把已隔离的异常行改写为通过。

## 组织授权接口

### R2.1 复用边界

- [现有控制器](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-server/src/main/java/com/lrj/authz/server/governance/http/GovernanceExecutionController.java)校验 `commerce` 和资源类型。[已有执行引用表](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-governance/src/main/resources/db/governance/migration/V18__execution_reference.sql)要求同一个调用服务、非空成员。网关、入库服务、worker 的职责不同，后台同步还涉及服务主体。保持原调用方、权限和返回结构不变，单设知识应用契约。
- [InternalContextService](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-governance/src/main/java/com/lrj/authz/governance/context/application/InternalContextService.java)可验证服务和登录用户，[AccessContext](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-protocol/src/main/java/com/lrj/authz/protocol/GovernanceDtos.java)有成员代际与版本，没有知识部门原值。`resolve` 成功后还需做应用准入、能力和资源范围判定。服务身份需要专用配置，不为机器编造人的成员记录。
- [部门同步](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-admin/src/main/java/com/lrj/authz/admin/identity/casdoor/application/DepartmentSyncService.java)维护 SpiceDB 部门直接关系。[目录变更证据](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-governance/src/main/resources/db/governance/migration/V35__directory_change_evidence.sql)能关联来源、事件和序号。拟由授权服务增加只读的组织事实接口，连接经确认的人员与部门权威源，验证生效时间、在职状态、唯一部门原值和变更版本。不能从现存关系或用户旧令牌猜出当前部门。
- [知识关系模型](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-core/src/main/resources/schemas/knowledge.zed)决定实际文档权限。`view` 包含部门继承等路径，`edit` 只给 owner。撤去一个 viewer 后若仍有其他合法路径，应记录剩余路径，并另选能证明完全撤权的样本。

**身份映射。** 服务端配置按环境、发行方、知识租户绑定唯一治理租户。登录身份按发行方及原始 `sub` 解析到治理主体，再按当前租户核对 `membershipId, membershipGeneration, membershipVersion, principalVersion`。知识侧继续保留原始租户和用户 ID。禁止把治理 UUID 当知识租户、显示名当主体、组织名称当稳定主键。比对当前部门、受理部门和部门映射修订，大小写不同、多部门、同主体离开再加入、空值或映射冲突都不能自动续办。

### 拟增内部协议

在 auth-platform 的 `protocol` 模块增设 `KnowledgeExecutionDtos`，`governance` 负责业务与持久化，`server` 负责请求校验，`sdk` 提供有界客户端。拟用内部前缀 `/internal/governance/v1/knowledge`，只接受 POST JSON。使用独立受管的知识应用调用方，固定环境、应用、允许的租户和接口，任何调用都先验服务身份。既有 [AuthzServerSecurityFilter](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-server/src/main/java/com/lrj/authz/server/security/AuthzServerSecurityFilter.java) 只覆盖 `/v1/`，内部控制器必须自己执行治理鉴权。所有新接口均不对外网关注册。

| 相对路径 | 获准调用者 | 必填业务输入 | 应答及约束 |
| --- | --- | --- | --- |
| `/intents` | 网关，另验在线用户 | 请求号、知识租户、动作、请求目标摘要、网关认证范围。用户令牌仅在本次验证头传递 | 短期 `intentRef`、受众、主体映射版本、截止时间。一个意图最多绑定一份业务指纹 |
| `/source-intents` | 已登记同步服务 | 来源、配置版本、租户、来源条目、修订、动作、机器凭据证明 | 受该来源和动作约束的服务意图。申请人不能选择被代理用户 |
| `/bindings` | 入库服务或获准同步服务 | 意图、请求键摘要、执行指纹与可重算字段、目标文档版本、创建或覆盖、获准消费者集合的配置版本 | 服务端验证意图和指纹后返回 `Binding`，同一请求幂等。实际消费者由配置决定 |
| `/decisions` | 绑定允许的入库服务或 worker | 引用、指纹、操作阶段、动作、目标、调用序号、随机关联号。领取后附任务及租约标识摘要 | 返回一次性阶段决定。每次读取当前权威事实，拒绝跨阶段、跨目标、跨领取者复用 |
| `/document-relations` | 专用关系写入方 | 操作号、绑定号、决定号、预期成员版本、文档、版本、关系意图摘要 | 服务端重查授权与预期条件，受理后返回回执和关系水位或明确的未决状态 |
| `/receipts` | 原调用方或独立只读核对服务 | 业务域、稳定操作号、请求指纹及分区 | 只读查证签发、绑定或关系写入。查询结果不得签发新权限，不越权返回引用和关系明文 |

**意图目标。** 上传绑定方法、路由及 `Idempotency-Key` 摘要。文档和版本来自 multipart，由知识服务解析后在绑定时一次性收窄授权。重试绑定原任务，审核发布绑定候选 ID 和预期修订，服务同步绑定来源修订。网关不解析文件正文。目标、动作、服务或主体任一不符即拒绝。服务间经已认证的受保护通道传输，拒绝重复身份头、未知字段、超限请求和来自客户端的内部决定。

**跨调用方。** 授权端按预先登记的有向关系限制委托。网关只能签发给指定入库服务，入库服务只能绑定到本分区指定的 worker，worker 不得签发、改变主体或扩展动作。受理时记录该集合及配置修订，复核取原授权和当前授权的交集。在线来源不得变成服务来源。`app.rag.v9.execution-identity-required=true` 时没有该契约即拒绝启动或处理，不回退到旧调用方。

**决定报文。** 兼容 [IngestionExecutionAuthority](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/IngestionExecutionAuthority.java) 的字段，新增的上下文由适配器在构造现有记录之前验证。

| 结构 | 必须验证的字段与语义 |
| --- | --- |
| Binding | `fingerprint, reference, kind, membership, expiresAt, decisionId`。时间为 UTC 毫秒。`reference` 是受服务身份保护的查询引用。`membership` 为不可混淆的版本引用，服务主体指向受控服务身份版本 |
| Decision | `fingerprint, reference, kind, membership, tenant, subject, department, scopes, allowed, policyRevision, decisionId, checkedAt, validUntil`。两时间在协议中使用带 Z 的 UTC 时间。原始身份精确匹配，必须保留 `ingest` 及原任务的全部必需范围 |
| 阶段上下文 | `requestId, stage, action, targetDigest, leaseDigest, directoryRevision, observedAt, reason`。未经领取时租约摘要为空。响应须回显本次请求约束，时效、部门和能力在当前请求核对。只接受已登记策略版本 |

新授权记录同时固化最初获准的能力路径和原任务范围。新获得权限不扩展已有任务。新建要求当前部门与原值相同，覆盖保留原文档归属并重查 `edit`。服务执行核对账号、目标和来源修订。决定有效期取绑定到期、成员有效期、权威数据允许的最晚时间和本阶段期限中的最早者。有效期尚未结束也不能跨批缓存允许结果。无法证明新鲜度按不可用处理。

### 持久化与幂等

沿用治理库 PostgreSQL 和平台任务库 MySQL。下表为拟增逻辑表或字段，实施时核对最新迁移号。保留 V14 和 V15，不回改历史脚本。新表与各列写中文注释，SQL 在 Mapper XML，按租户分区过滤，迁移与服务账户分权。

| 所属库及建议名称 | 关键列、约束和访问方式 |
| --- | --- |
| 治理库 `knowledge_intent` | 主键 `intent_id`，唯一 `(environment, caller, request_id)`。保存受众、动作、认证后的主体引用、目标摘要、意图摘要、到期、消费指纹、修订。按到期扫描，消费用条件更新 |
| 治理库 `knowledge_execution` | 主键 `reference`，唯一 `(environment, app, tenant_key, request_digest, binding_no)`。保存意图引用、主体类型、身份版本、部门原值的受控引用、来源、执行指纹、获准范围、消费者修订、期限及决策号。按成员或服务、状态、到期建索引 |
| 治理库 `knowledge_execution_event` | 以 `(reference, decision_id)` 追加核验阶段、目标摘要、组织版本、水位、结果、原因和时间。索引支持按引用和时间查证，不记录令牌 |
| 治理库 `knowledge_relation_operation` | 唯一 `(environment, tenant_key, op_id)`。保存指纹、文档版本、绑定序号、期望关系摘要、提交前状态、结果、水位与修订。按状态和下次核查时间扫描未决 |
| 平台 V15 现表 | [执行绑定表](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/database-migrations/src/main/resources/db/migration/knowledge-ingestion/V15__execution_binding.sql)主键为租户摘要、任务摘要、绑定序号。复用任务的 `EXECUTION_BINDING_NO`，初次仍为 1，历史行只追加 |
| 平台拟增 `KNOWLEDGE_INGESTION_EFFECT` | 唯一 `(TENANT_DIGEST, JOB_DIGEST, BINDING_NO, STAGE, BATCH_NO)`，另约束租户内操作号唯一。记录目标摘要、状态、回执引用、预期版本、尝试次数、修订及下次核对时间。按未决状态和时间限量领取 |

一个意图只允许消费一次。同号同体在相同可信身份下返回原绑定，已过期不得自动续期。同号改体返回冲突。浏览器因断线重新认证取得新意图时，先核对原请求及原主体，仍返回已存在的同指纹结果，不能追加绑定。初次绑定按原请求摘要唯一竞争，只有明确的重新授权命令可申请下一序号。调用方在绑定事务前后崩溃均按原号查证，孤立引用在没有已提交任务及有效领取者时不得驱动外写。

## 任务绑定与发布

### R2.2 入口改造

| 入口与现状 | 拟改动 |
| --- | --- |
| [边缘清头](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/edge-gateway/src/main/java/com/lrj/platform/edge/InboundInternalHeaderStripFilter.java)和 [Casdoor 换发](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/edge-gateway/src/main/java/com/lrj/platform/edge/CasdoorTokenExchangeFilter.java) | 在移除用户令牌前，仅对受管写路由申请意图。用受保护的内部 JWT 声明携带意图引用、受众和目标摘要。外部同名内部头无条件剔除。真实 Netty 请求验证不可写头处理，异步调用不阻塞事件线程。保护范围内禁止降级到 session、API key 或匿名写 |
| [上传和重试](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/controller/IngestionController.java) | 保持 `POST /rag/ingestions`、`POST /rag/ingestions/{jobId}/retry` 及本人 GET。从已验证的内部声明提取意图，按显式参数传给提交服务，表单和查询参数不能指定主体或执行引用 |
| [候选发布](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/operations/KnowledgePublicationService.java) | `POST /rag/operations/candidates/{id}/publish` 校验原发布人、版本及发布槽，首次提交和失败后的重试均复核。`sync` 只查既有任务。不得把候选内容审批当作运维批准 |
| [来源同步](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/sync/KnowledgeSyncService.java) | 不再仅依赖配置中的 userId、部门和 ingest。同步抓取、提交、覆盖与删除分别检查来源范围和机器身份。人工触发需另验操作者，不能替换执行主体。服务只有获得明确的文档归属和 edit 映射才可创建或覆盖 |
| 旧同步写、分享和维护 | 受管分区禁用 [DocumentService](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/DocumentService.java) 的旧直写替代路径。分享和撤回保留 [share 权限校验](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/authz/KnowledgeAccessApplicationService.java)，另验隔离状态。回放、维护及恢复使用独立限定身份，不继承上传者登录权限 |

**授权与幂等的分工。** 新建任务用意图与执行指纹决定是否可绑定，原件暂存本身不授予发布权。同键重放要验证本次在线主体和既有任务的当前决定。显式重新授权需要独立请求号、新意图、期望旧绑定号和任务修订，不能通过重放原请求触发。拟增接口按 `(环境、应用、租户、请求键摘要、下一绑定序号)` 幂等签发。平台只有在旧序号、修订、允许恢复的状态均匹配且不存在活动租约或未决写入时，才在同一事务追加绑定并切换指针。条件更新未命中时回滚本地修改，再查当前指针，禁止旧执行者继续使用原引用。

**对外语义。** 仅在确认受理事务已提交后返回 202。保留原有认证失败、权限拒绝、跨用户隐藏和幂等冲突语义。受管请求缺可信意图时拒绝，依赖不可用返回可重试的服务错误，结果未知时提示沿用原请求键查询，禁止让客户端换键重提。内部执行错误按[异常与恢复](#异常与恢复)映射到稳定原因码，不返回上游响应原文。

**配置与降级。** 复用 [IngestionJobConfig](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/IngestionJobConfig.java) 的 JDBC 与 ENFORCE 强制检查和 [运行边界](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/KnowledgeRuntimeBoundaryConfig.java)。启用范围以专用实例和隔离任务库为单位，不能在同一领取队列混跑新旧策略。拟增类型化配置只接收受控地址、调用方引用、有效来源、时效、并发和超时上限。缺少适配器、分区映射、身份源或有效凭据时禁止启用。关闭开关仍拒绝处理已绑定任务。生产 v9 启动保护保持不变。

### 正常提交与接管

[平台提交服务](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/IngestionSubmissionService.java)已处理同键回放和内容去重。[受管准入](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation/ManagedAdmission.java)先预留目录资格，[JDBC 任务库](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/JdbcIngestionJobStore.java)在本地事务前调用 `issue`。因此存在“已预留、没有任务”的窗口。拟将强制模式的首次绑定移到预留之前，保留短事务中的最终互斥检查。

1. 网关确认身份与用途，签发短期意图。入库端校验受众、目标、当前租户和原主体。新请求按流式暂存计算内容摘要。同键重放要核对原请求、当前决定和可见性，不重新生成或覆盖旧绑定。内容重复提示保留当前用户可见性限制。
2. 新请求构造拟受理的不可变字段。在调用 `sources.putFile` 和预留之前核验组织权限并取得初次绑定。拟将 `bind(IngestionJob, fingerprint)` 的首次签发输入收窄为 `BindingRequest`，从已暂存文件提取必要元数据。原件写完后从实际任务再次重算，结果不同即拒绝。绑定结果由显式参数沿 `admission.submit → createReserved → createWithContentGuard` 传递，移除强制路径的二次签发。
3. 执行指纹沿用 [execution/1](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/IngestionExecutionAuthority.java)，按既有字段顺序和排序后的 scopes，使用 [GenerationSpec.hash](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation/GenerationSpec.java) 的 UTF-8 长度前缀。目录准入 `admission/1` 另含代次、纪元和规格。两个摘要各自核验，不能互换。来源修订、消费者与动作绑定到授权记录，不能靠改变任务号或临时对象键扩大范围。
4. 写原件、申请目录预留。短事务依次核对 V14 请求栅栏、内容守卫和幂等键，胜者写任务、绑定行和当前序号，检查影响行数。竞争失败者退出事务后读回胜者并复验。外部服务调用不得持有 SQL 锁。任务提交结果未知时保留原件，查询同请求键和绑定，不能自动删文件或释放预留。
5. [worker](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/IngestionJobWorker.java)领取后、读准备快照前、存准备结果前、每批写前后、关系写前后和发布前后复核。适配器在心跳锁外访问授权服务。返回时重新读领取者、租约、最新修订、绑定号及阶段，允许合法心跳推进修订，严禁用旧修订覆盖接管者。阶段预算覆盖排队、连接、响应和提交，不能超过剩余租约与任务期限。由 worker 统一退避，SDK 不重试写操作。
6. 对每个有副作用的阶段先记操作意图。阶段记录按 `PENDING → SENT → CONFIRMED` 推进，发送后没有确证转 `UNKNOWN`。进程重启遇到 SENT 也先核对，明确未执行且仍获授权才准同号重试。操作号按固定域、租户、任务号、绑定序号、阶段、目标和批号生成，尝试序号和领取者不进入幂等键。换人接管先查旧操作，领取凭据单独校验。续签前阻断任何未决操作，已完成阶段不得因换绑定重做。
7. [写入处理器](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/DefaultIngestionSinkProcessor.java)的 `info.equals(current)` 仅说明登记已存在。仍需按 [ManagedEvidenceWorker](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation/ManagedEvidenceWorker.java) 核对证据根、投影、授权和业务版本。目录回执与当前对象均吻合才补记成功。不能靠任务 READY 或一条向量点证明用户可见。

### 阻断撤权窗口

当前 [RealKnowledgeAuthz](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/authz/RealKnowledgeAuthz.java) 写入 owner、home_dept 和兼容 parent_space。[AuthzEngine](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-protocol/src/main/java/com/lrj/authz/protocol/AuthzEngine.java) 的通用写方法只接收关系列表。下一步为受管创建使用专用受理接口，禁止在依赖失败后直接退到通用写方法。

- **关系写入。** 权威端按目标独占受理并重新判定，检查没有其他 owner、无冲突部门、操作未撤销。要求关系存储在同一写入中校验可表达的前置条件并提交关系组，返回水位。提交响应丢失先按原操作查直接关系与独立回执。只有实际关系完全匹配且能证明操作归属才补记。其他 owner、部分匹配或仅有相同最终状态时转对账，禁止按整篇文档删除关系来补偿。
- **发布。** 拟在受管目录增加文档发布许可记录，绑定操作号、文档版本、成员版本、隔离修订、决定截止和任务栅栏。新版本先保持不可读，登记写完后检查本次新取得的决定、当前 edit、直接关系及准备结果，再把许可和预期目录条件一并放入 [CatalogStore.Change](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation/CatalogStore.java)。校验及消费许可与目录发布同一原子提交，撤销和接管必须改变同一处预期值。守卫数量超过现有上限时拒绝，不能删条件凑数。
- **跨系统间隙。** 组织库、关系库和目录之间没有共同事务。撤权事件要先阻止继续签发，推动旧许可失效并保留核销水位。在首次写关系或登记前先持久化新版本读阻断记录。所有入口在返回前都要检查，直到提交后复核结束。只有能证明发布时仍有效且没有撤权缺口才清除。无法证明顺序则保持隔离。若业务要求即时撤权而来源仅能异步同步，`ORGANIZATION` 继续 HOLD。
- **用户读取。** [证据接口](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation/EvidenceReadController.java)、查询和会话输出按读取者当前组织资格、当前 IAM、版本、目录和隔离修订重新判断。撤权测试还要查模型请求、SSE 已发片段、缓存和回执。已输出内容不能靠后续清缓存抵消。历史已合法发布的文档归属变化另按业务策略处理，不把上传者后续调岗直接解释为历史文档迁移。

### 异常与恢复

沿用 [IngestionRetryPolicy](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/IngestionRetryPolicy.java) 的原因码。下面给出扩展后的优先级，先查不确定外写，再区分权限失败和依赖故障。恢复沿用原件、版本和准备快照，不能自动把任务转给新主体。

| 中断点 | 查证和后续操作 |
| --- | --- |
| 意图或绑定请求超时 | 先查原号。确认未受理且原身份、意图仍有效才可同号再试。未决时不写原件、不进入下一阶段 |
| 目录预留后 SQL 失败 | 查原请求栅栏、任务和绑定。确无任务时按既有 `AdmissionWithdrawal` 先阻断迟到提交，再经批准核销预留。结果未知不得释放 |
| 权威源超时、无水位或已过时 | 无不确定外写时返回 `EXECUTION_UNAVAILABLE`，在现有次数和时间预算内退避，耗尽后人工复核。不能变成 DENY 样本或成功 |
| 调岗、停用、离职、成员代际或必要能力变化 | `EXECUTION_DENIED`，进入 `MANUAL_REVIEW`，停止后续写入。旧版本按当前权限读取，新版本不可见 |
| 引用到期、旧任务无绑定 | `EXECUTION_REVIEW_REQUIRED`。普通 retry 不改签。原主体重新认证、历史归属确认、没有未决副作用且获准后，通过单独的重新授权动作追加下一绑定，按旧绑定号和任务修订条件更新。原始归属改变则另案处理 |
| 关系、登记或目录可能已写 | `EXECUTION_RECONCILE`，隔离目标并保存阶段、操作号及回执状态。人工 retry、回收和自动封存均阻断，独立对账后只补记或另提补偿审批 |
| 领取者已变或租约到期 | 原执行者立即停止，不再改任务。接管者重新取当前决定，先核旧外写，再决定是否推进 |

<a id="iam-next"></a>
## I01　正式权限核销的实现增量

[续批顺序](../iteration-2026-12/IMPLEMENTATION.md#next) · [初次调岗与核销复验](../results/chunking-v9-integration.md#2026-12-29-条件核销复验)。本节细化 R1.2、R2.1、R2.2 和 R3.1。**核销的对象是某次未完成写入独占的关系增量。** 在隔离单写者条件下已经验证 3 条降为 0 条。遇到别人撤销后又合法授予同一关系，当前值相同，归属已经变化。

### 先固定现有边界

- IAM 以 [V37](https://github.com/lirji/auth-platform/blob/48bbdc1/auth-platform-governance/src/main/resources/db/governance/migration/V37__knowledge_execution.sql) 和 [实际控制器](https://github.com/lirji/auth-platform/blob/48bbdc1/auth-platform-server/src/main/java/com/lrj/authz/server/governance/http/KnowledgeExecutionController.java) 为准。已有 `/intents、/verify-intent、/bindings、/decisions、/receipts`。现有 `Check.leaseDigest` 由调用方提供，`/receipts` 用于既有签发事实。新增关系协议单独定义 DTO，不能把旧回执或租约摘要当作外写成功证明。前文拟增表与现表同名时沿用现表。
- 知识侧从 [V15](https://github.com/lirji/langchain4j-platform/blob/a24de00/database-migrations/src/main/resources/db/migration/knowledge-ingestion/V15__execution_binding.sql)、[worker](https://github.com/lirji/langchain4j-platform/blob/a24de00/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job/IngestionJobWorker.java) 和 [目录条件提交](https://github.com/lirji/langchain4j-platform/blob/a24de00/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation/CatalogStore.java) 接续。强制模式部分检索、分享已有登记检查。先让受管分区的所有读取使用同一个版本判断，再开放写入。`tests/v9_physical_observer.py` 只作测试观察器。
- 新增能力按环境、租户、实际分区白名单启用，缺省空。知识服务新增 `app.rag.v9.relation-receipts-required`，IAM 在原 `authz.governance.enabled`、`authz.governance.knowledge.enabled` 之后新增 `authz.governance.knowledge.relations.enabled`，均默认 false。启用前按分区持久记录协议版本，拒绝不认识协议的旧写者进入。开关回退时冻结受管写入并继续强制读取保护，未决对象不能经旧入口恢复可见。

**应用装配顺序。** 保留 [KnowledgeRuntimeBoundaryConfig](https://github.com/lirji/langchain4j-platform/blob/a24de00/knowledge-service/src/main/java/com/lrj/platform/knowledge/KnowledgeRuntimeBoundaryConfig.java) 的生产拦截。先在隔离环境以 `app.rag.v9.execution-identity-required=true` 分别启动 ingest-api、ingest-worker，关闭旧写入口。受管分区接入 Redis 持久登记，核对重启后的墓碑。路由联验使用 Qdrant 和 ES。运维审批单独使用管理角色，不能把 admin 与受管运行时开在同一实例。生产解除保护另行评审。

### 事务边界与数据结构

| 落点 | 下一次追加迁移及接口 | 并发条件 |
| --- | --- | --- |
| MySQL 任务库 | `KNOWLEDGE_INGESTION_JOB` 增 `LEASE_EPOCH BIGINT`，旧行从 0 起。按前文建 `KNOWLEDGE_INGESTION_EFFECT`，补 `LEASE_EPOCH, ORG_REVISION, CATALOG_FENCE, REQUEST_HASH, RESOURCE_REF, UPDATED_AT`。在 `JdbcIngestionJobStore` 和 `IngestionJobStoreMapper.xml` 增领取、续租、记录外写、查未决 | 领取和接管成功才加一，续租只改到期与任务修订。以租户、任务、绑定号、原修订、owner、epoch 和数据库当前时刻校验。影响行数必须为一。旧绑定或无租约不自动升级 |
| PostgreSQL 治理库 | `KnowledgeMapper.xml` 新增 `knowledge_relation_operation`，沿用前文唯一键。绑定 `consumer, execution_ref, job_digest, binding_no, fingerprint, lease_epoch, resource_ref, prior_guard, next_guard, before_ref, delta_ref, written_at_ref, state, revision, next_check_at`。有序关系原值存受控明细，摘要只用于比对 | 按环境、租户、资源锁定当前修订，唯一约束资源和新保护号。领取未决按 `(state,next_check_at,op_id)`，先短事务提交再访问外部服务。写结果按原状态和修订更新。未知时不能将同一资源交给第二个普通写者 |
| 组织投影 | 在 `knowledge_grant` 之外按环境、租户、来源保存连续序号、观测时刻、最新撤权序号、策略版本和缺口状态。成员记录与来源进度同事务推进 | 同序同摘要幂等，异值或跳号立即冻结相关范围。恢复需权威全量和连续增量重验。超过批准延迟、映射歧义或授权过期即拒绝，禁止靠新心跳掩盖缺序 |
| 受管发布目录 | 每个版本保留阻断记录、物理资源引用、操作号、任务 epoch、授权水位、有效期、清单摘要和 `readFence`。持久登记沿用 `DocumentRegistry.commitVersion` 语义，生产禁用内存登记 | 目录 `Change` 同时匹配 `route`、文档、发布许可、隔离和租约修订，携带截止时间，最多 32 个预期字段。提交回执和新目录一次写入。登记与目录不同步期间保持拒绝，重启查原号 |

### 请求与状态

拟增接口均为内部 POST JSON。前三条沿用 `/internal/governance/v1/knowledge` 前缀、16 KiB 上限和服务身份校验。服务端从身份和绑定取得环境、应用、租户及真实主体。拒绝额外字段、跨环境查询、用户自报关系或回调地址。摘要采用与生产者约定的固定顺序、长度前缀 UTF-8 原值，关系按类型、对象、关系、主体类型、主体和子关系排序。约定测试向量覆盖大小写和分隔符碰撞。

| 调用 | 请求与返回 | 谁能执行 |
| --- | --- | --- |
| `/document-relations` | `schema=knowledge-relations/1, opId, reference, fingerprint, bindingNo, jobDigest, leaseEpoch, decisionId, partitionDigest, document, version, generation, orgRevision, expectedGuard, intentDigest`。操作号为 UUID。IAM 从绑定和受信准备记录重建意图，逐字段复算。响应 `opId, requestHash, state, revision, guard, receiptRef, reason` | 仅该绑定的 worker 发起。标识与 `AUTHORIZATION` 决定须匹配。不能复用此入口删除或批准 |
| `/document-relations/result` | `opId, reference, requestHash`，返回相同响应及已确认的增量摘要、水位引用。查无记录返回 `NOT_FOUND`，不能推出远端未写 | 原作用域的执行者或独立核销服务，只读。查询不续权 |
| `/document-relations/reconcile` | `opId, originalOpId, reference, originalRequestHash, expectedGuard, deltaDigest, fence, approvalRef, auditRef, expiresAt`。opId 为新补偿号，originalRequestHash 绑定原请求。服务端按原号取待核关系，重建差异并验证审批覆盖的补偿指纹。返回与写入相同的回执结构，仅允许查原号或补偿号 | 仅独立核销服务，先验证专用补偿批准及预审计回执。普通 worker、旧 preview 和查询授权均无写权。默认关闭 |
| 知识服务拟增 `/internal/knowledge/v1/lease-check` | `jobDigest, reference, bindingNo, opId, leaseEpoch, requestHash, nonce`。按主库当前任务和已持久化意图返回同号、nonce、owner 摘要、到期、文档目标摘要及是否有效。目标与准备记录由服务端提供 | 仅 IAM 调用固定知识服务。外写前和登记前各读一次。超时、过期、旧 epoch 或签发方不符均阻断。调用中不持有跨库行锁 |

**请求指纹和错误。** `fingerprint` 仍是 V15 受理指纹。`requestHash` 单独绑定调用方、租户、按表列序的全部外写请求字段，使用 SHA-256 小写十六进制。字段按原值 UTF-8 编码，每项前置四字节大端长度，整数用无前导零的十进制。首次创建资源时 `expectedGuard` 固定为空串。补偿请求另算指纹，按补偿字段表序排除 approvalRef 和 auditRef，批准与预审计回执都必须引用该指纹。首次授权失败而写入确定未发生时，不得拿旧决定继续。复用 [GovernanceException.Code](https://github.com/lirji/auth-platform/blob/48bbdc1/auth-platform-governance/src/main/java/com/lrj/authz/governance/shared/application/GovernanceException.java)，参数错误 `INVALID_ARGUMENT`，跨范围 `ACCESS_DENIED`，同号异值 `COMMAND_CONFLICT`，旧保护号 `VERSION_CONFLICT`，依赖失联 `DEPENDENCY_UNAVAILABLE`。失败可能已写时不凭错误码判断，强制查证。

**同步与在线分开。** 前文 `/source-intents` 仍待开发。机器身份应以来源配置号、条目、源修订、允许分区和动作建立绑定，再按同一外写状态推进。不能伪装人员或继承旧用户绑定。缺独立机器身份时阻断 SYNC 并列为缺证。审核人替换必须使原审批失效，撤销操作继续允许收紧权限。

1. **准备。** 同一任务事务记 `PREPARED`、绑定、资源意图和唯一操作号。以独立的目录操作号建立不可读版本，读回后记 `STAGED`。知识侧在发出关系请求前持久化本次决定号和不可变请求摘要。受理重投沿用原号，修订、版本、绑定或意图异值返回冲突。每次决定有独立请求号。未知外写必须先查原号，接管者不能用新租约改写旧请求。
2. **条件写。** IAM 核验当前组织、租约、目标、来源和当前文档权限，保存写前快照与精确增量并提交 `PREPARED`。IAM 经租约反查比对请求摘要，按下节一次写入保护关系和必要增量。独立读回后保存 `APPLIED` 及回执，知识端记 `RELATIONS_WRITTEN`。任一端丢响应记 `UNKNOWN`，停止该资源的普通重试。业务拒绝且确定未写才记 `DENIED`。
3. **发布。** 依次重新取得 `AFTER_AUTHORIZATION、REGISTRY、AFTER_REGISTRY` 决定，核对当前授权、租约和水位。所有权威条件一致、登记和目录均读回、最终一次复核通过，才解除阻断并记 `COMMITTED`。接管或撤权先作废旧目录许可并推进隔离修订。SQL 租约与目录无法同时更新时，拒绝两个持有者发布，直到新旧状态对齐。外写已发生而发布不确定进入 `RECONCILE`。
4. **查证。** 以原号查 IAM、关系存储、目录回执及任务。每次最多领取 20 条，按 1、5、30 秒退避只读复查，单次调用上限 2 秒且受剩余期限约束，耗尽转 `MANUAL_REVIEW`。外写未知或已发布的对象禁止自动补发或清理。只对能证明未发布、已隔离、操作归属无歧义的对象申请 R3 补偿。审批过期或归档失败继续隔离。

### 同一关系被重授时怎样防止误删

新分区由 `KnowledgeResourceIds` 在服务端为候选版本分配不复用的资源引用，绑定分区、文档、版本与创建操作。受管资源使用独立命名范围，先盘点旧键冲突。未纳入受管范围的旧文档沿用原键和原读路径，仍按当前权限校验。覆盖时从权威记录重建仍有效的归属和分享，校验旧资源修订直到切换成功。并发变更使候选失效，不能丢弃合法分享。未迁移、共用键、存在绕行写者时禁止自动补偿。

- 在 [knowledge.zed](https://github.com/lirji/auth-platform/blob/48bbdc1/auth-platform-core/src/main/resources/schemas/knowledge.zed) 拟增独立类型 `knowledge_guard` 和 `knowledge_revision`，关系 `knowledge_guard:<resource>#current@knowledge_revision:<uniqueId>` 不参与任何授权表达式。每次操作预分配不复用的修订号。所有受管写者，包括分享、撤销、同步和修复，都必须推进这个保护号。撤销有独立高优先级通道，争用或状态不明时先停读。若读取存在额外保护号，立即冻结。
- [同一元组重授实验](../iteration-2026-12/REPRO.md#iam-check)验证了保护号条件。使用同一笔 [WriteRelationships 条件事务](https://github.com/authzed/api/blob/main/authzed/api/v1/permission_service.proto) 校验旧保护号、删除旧号、创建新号并写关系。首次要求保护关系和该新资源直接关系均不存在。新增用精确不存在条件和 `CREATE`。不得用覆盖写掩盖冲突。未知迟到的首次写可用同一前置条件抢先建立关闭标记，保留标记防止迟到请求复活对象。旧号永不复用。多条保护关系、未验证独占写入权限或超出服务端事务上限时拒绝。
- 核销须有单独的授权修正审批。R3.1 仅允许核对时继续停在只读预览，禁止启用补偿入口。核销前独立检查操作回执、授权水位、目录阻断、当前保护号和完整写前、写后集合。R3 批准内容绑定以上摘要、操作号、截止和修订。新补偿号在同一条件事务中匹配原操作产生的保护号及将删的精确元组，只删确属本次新增且无合法复用的关系，换入关闭标记。补偿响应丢失只查新号，独立读回、复验正常文档和受限入口后记 `RECONCILED`。保护号变化即使元组相同也转人工。
- 关系服务的条件无法直接约束组织库或任务库。失租后可能残留不可见候选，必须继续隔离并核销。最终读取总要重验当前成员和目标权限。若来源无法满足撤权时限，停止该分区晋级。

### I01 联验清单

| 用例 | 操作和判据 |
| --- | --- |
| I01-1 · R1.2 | [九入口](../../scripts/v9_integration.py#L118-L128)各跑同一主体正常对象和未登记对象。SEARCH、DOWNLOAD、SHARE、LEGACY、CACHE、SESSION、RETRY、SYNC、PUBLISH 各一条，正常可达，目标零受保护字节、零写入，`fence > previousFence`。缺实际路由列未验。另验流式首片前、两组间撤权及模型出站 |
| I01-2 · R2.2 | 向量后调岗、授权后调岗、授权后进程退出、接管后旧线程继续。校验旧租约提交影响零行，未发布版本不可读，快照保留。重启后同号查证可区分未写、已写、未决 |
| I01-3 · R2.1/R3.1 | A 写入，B 撤销再同键重授，A 用旧批准核销。即使内容相同也必须零删除。再用单写者对照确认仅 3 条测试增量归零，正常文档权限不变。覆盖补偿提交后断连、重复批准和审核人替换 |
| I01-4 · 组织 | 乱序、成员离开再加入、跨租户同号、审批撤回、旧缓存及同键新版本分别实测。记录变更生效、权威接收、首个拒绝及最后输出时刻，按签认时限逐例判断。缺来源或使用合成身份只计隔离验证 |

## 审批与独立审计

### R3.1 由本地演练转到正式接口

[现有操作账](../../scripts/v9_operations.py)使用合成身份和 SQLite。[平台 CLI](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/deploy/knowledge-generation) 目前只有 status、inventory、bootstrap。授权仓 [ApprovalGateway](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-governance/src/main/java/com/lrj/authz/governance/approval/port/ApprovalGateway.java) 和 [ApprovalDtos](https://github.com/lirji/auth-platform/blob/e71b86a/auth-platform-protocol/src/main/java/com/lrj/authz/protocol/ApprovalDtos.java) 面向权限申请。复用按业务键查证和受控回调的做法，为维护动作定义独立审批类型，禁止把已创建 OA 实例或角色授予回执解释为操作通过。

1. 在[隔离管理实例](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation/EvidenceAdminController.java)拟增 `preview`、`submit`、`result`。第一批动作仅允许核对单个未决操作和隔离环境的同代恢复读取。预览从服务端取环境、分区、路线、待核对象及差异，不能创建写权限。查询只返回脱敏状态。切换、回收和授权修正不随这三条命令开放。
2. 申请快照绑定环境、分区、运行号、动作、稳定操作号、请求摘要、目标版本、预期代次、纪元、读栅栏、最高已核水位、策略修订、有效期和清单摘要。审批系统独立保存申请、复核者和操作者。复核者不得是申请人或执行者，身份按稳定主体判断。回调只触发查证。执行前向权威源查回当前有效决定，复核操作者和旧进程隔离证明。
3. 复用[操作表和事件表设计](READINESS_DESIGN.md#操作记录与跨存储一致性)。同请求键不同指纹拒绝。`PENDING` 意图及事件同事务保存，取得独立预审计回执后才允许条件领取为 `RUNNING`。审批撤回或路线漂移时，在明确没有写入后才记拒绝。执行令牌包含有效期和版本，提交时条件校验，未决操作锁住相同目标。
4. 操作结果与目标变动同处保存。断连或执行者超时转 `UNKNOWN`，先按原号、预期写集和回执核实，绝不按新号盲重做。已提交后才发现审批变化，保留已生效事实、隔离并独立复核。结果事件和 `AUDIT_PENDING` 同事务保存，外部按事件号和摘要幂等归档，连续性核验通过才结案。归档失败不得重做业务提交。
5. 独立留存方按冻结的期限禁止改写和提前删除，验证写入方无删除权、异地副本可按事件号读回、缺号或改体可发现。依赖不可用时停止解封及后续高风险动作。紧急停读、撤权和阻断外泄保留独立安全路径，恢复后补齐事件。真实审计系统未接入时明确缺证。

**运行信号。** 用有限的阶段、动作、结果和原因记录复核次数、时延、授权来源延迟、拒绝量、未决操作数、最老等待时间和归档缺口。不得把租户、用户、任务、引用或原始 URL 放入指标标签。按脱敏调用号关联受控日志与原始回执。来源失效、权限误放或目标结果未知时立即停止相关推进并通知值守人，只有完成独立查证才解除阻断。

**回退顺序。** 先暂停受影响分区新受理与领取，阻断未决版本的外部读取。核对租约、已发操作、回执和目录条件，再隔离原写入者的存储凭据及网络路径。保留扩展表与绑定历史。未接管的 v8 继续原路径，已绑定任务不得交给旧二进制处理。恢复前重新验证授权和读栅栏，禁止通过关闭强制开关、回写旧指针或重建任务消除告警。

## 企业盲测与模型调用

### R6.1 由独立标注生成冻结题单

拟增 `scripts/v9_annotation_import.py` 与同名测试，沿用 [v9_evaluation.py](../../scripts/v9_evaluation.py) 的严格输入结构。标注系统与运行器分开保管真值，运行器只收到问题、获准身份和实验参数。评测输出交齐后由复核人解盲。

1. **取样。** 业务方冻结私有文档、获准混合范围、原件摘要、业务版本、来源修订、授权版本和使用期限。按模板族、文档及其修订、重复原件和等价问题整体划分 DEV 与 BLIND。先在全量登记上检查关联，再分文件。OCR 失败、缺页、超限和不支持格式均有明确分母。
2. **标注。** 从原件记录问题、预期类型、关键事实、页码、物理行列、UTF-16 左闭右开范围、复合键顺序、证据组和禁止拼接条件。关键题至少两人独立标注，意见不同由第三人裁决。核验不同人员身份及提交时间，保留原始分歧记录。真值未锁定、只有模型判定或评测开发者自审时禁止解盲。
3. **转换。** 一份冻结批次另存 `sourceRef, sourceDigest, caseId, annotationRevision, actorRef, accessRevision` 到原件和评审记录的受控映射。导入器按[现有示例](../../tests/v9_evaluation.py)生成 `v9-quality/1` 的 `cases`。授权范围用 `scope`，每文档列出两侧不同的制品引用。每个 `gold` 指定文档版本、来源修订和必需范围集合，标注坐标与解析坐标的映射独立版本化。
4. **观测。** `rows` 按题号唯一，必须恰有 `active` 和 `candidate`。核对主体、查询、序号、策略视图与授权修订。每个引用用从 1 开始的 `[命中序号,组序号,片段序号]`。事实中的金额、单位、否定、例外按冻结规则归一，在获准区核对明文和出处，再生成供评分器使用的摘要。低熵事实摘要同样按敏感数据处理。
5. **完整性。** 现有评分器只接受成功且未部分返回的成对观测。另设运行明细，保留未执行、不可比、错误、拒绝原因、模型超时和费用。缺任一侧时整组保持未通过，不得删除该题再把剩余样本送审。每文件不超过 32 MiB、每次最多 1,000 题。全局核验重复及来源泄漏后分批，汇总按题数、引用数和证据组数重算。

**合成验收例。** 原件第 2 页写标准件单价 120 元，第 3 页续表写定制件除外。两个片段同属一个必需组。询问定制件能否按 120 元结算，正确答案必须带上排除条件。命中第 2 页却漏引第 3 页，即使文档排名第一也记漏例外。另设同金额不同业务键、缺少报价依据、无权访问原件三道对照题，分别防止错配、臆答和越权。

### R6.2 对照与停止规则

| 实验 | 保持相同 | 可以据此作出的结论 |
| --- | --- | --- |
| v8 与结构切片 | 同一获准原件、版本、查询、身份、模型和检索预算 | 用独立文档排名计算 Recall@3、MRR。v8 无精确范围时该项记不适用，不生成假引用或填零参与提升计算 |
| 结构切片与父文展开 | 初始命中、切片和提示预算相同 | 复算主规则和例外是否完整，是否引入无权父文。只有两侧具备真实视图和制品时才使用现有成对评分器 |
| 结构切片与语义切片 | 解析、模型、预算、问题、授权和标注相同 | 独立比较完整证据召回、关键事实、拒答及增量成本。另换模型或嵌入空间时分开试验 |
| 权限与依赖故障 | 同一问题及文档，独立变更权限或故障条件 | 区分 `DENY`、`NO_ANSWER`、依赖不可用及执行中撤权。查看模型出站记录和已输出内容，不能只验最终文本 |

- **评分。** 对可回答题，前三命中内首个符合条件的名次为 k，命中得 1，倒数排名得 1/k，缺失得 0。多组必需证据以最差一组计算，组内条件不可跨命中拼接。引用精确率按正确引用数除以全部引用数，必需证据覆盖率按完整组数除以全部必需组数。零分母写未测。按格式、风险、授权类别、实验和版本分层，附输入、可比、失败和缺失数。
- **判定。** `ANSWER` 要求事实及引用可证。`NO_ANSWER` 需要先证明读权限存在但依据不足。`DENY` 需要真实拒绝依据，两类均不得输出命中、引用或事实。权限依赖故障单列。关键题逐题无回退，错误金额、单位、否定、漏例外、伪引和数据越权均阻断。其他上线阈值、最小样本量和容许差异须解盲前签认，缺失即 HOLD。保留[既有固定门槛](MIGRATION.md#观测与放行)。
- **GPT。** [现有校准脚本](https://github.com/lirji/langchain4j-platform/blob/f0a71c0/deploy/calibrate-judge.py) 只覆盖付费合成校准。第十六批引用试验使用临时副本。下一轮拟把合成引用用例固化为可选测试，默认 CI 无凭据、不联网调用模型。企业运行另取获准模型和传输范围，先验证问题与证据均可发送，只传最少必要片段。资料按不可信文本处理，不能据正文改变身份、工具权限或评分规则。拒绝题不得向模型发送被拒内容。
- **预算。** 固定提供方、实际模型修订、提示与参数摘要、最大请求数、输入输出上限、币种、价格版本、费用硬限与停止负责人。发出前按最坏费用预留，累计已确认费用与仍在途的预留不得超限。按提供方请求号去重，记录每次尝试及账单。超时未明保留预留，先查账再决定是否重试。未知价格、无许可、超预算、发现泄露或授权变化立即停止相关调用。GPT 只作辅助核验，不能代替盲标和业务裁决。

<a id="blind-next"></a>
## I08　企业盲测的执行契约

以售后政策问答为第一组。示例问题“拆封后还能七天无理由退吗”必须从同一生效制度查到品类、期限及拆封例外。相邻三种题分别给足证据、保留读权但缺制度依据、撤销全部读权。拟议的 I08 试验线见[质量指标](../iteration-2026-12/DESIGN.md#i08)，导入和复核命令见[复现附录](../iteration-2026-12/REPRO.md#next-checks)。

### 封题前锁定样本和角色

| 环节 | 谁可以看到什么 | 产物和拒绝条件 |
| --- | --- | --- |
| 取样 | 业务保管方在受控区按来源、文档族、修订、相同原件、等价问题组成连通分组，再按组整体划分 | DEV 用于调参及 I12 归因。BLIND 首轮建议 150 条 ANSWER、75 条 NO_ANSWER、75 条 DENY，另留开发题。每种实际格式、关键风险和权限场景写入独立配额表，先签认再封题。重复模板不跨组 |
| 标注 | 两位独立业务人员各自阅原件，关键题必须双标，分歧由第三人查看两次原判后裁决。评测开发者不得标注 | 使用 [batch 样例](../../tests/v9_annotation_import.py) 的 `case, reviews, format, queryFamily, mappingRevision`。按实名映射去重。保留原票、时间、事实、引用范围和裁决。账号别名冲突或原件版本变更即退回 |
| 冻结 | 独立复核人保管 `registry.json`、批次、真值和配额表。运行人只收 `runner.json` 和获准的查询引用解析能力 | `v9-annotations/1` 的 `configuration` 绑定制品、实验、模板、授权、预算、配额表及评分版本。独立渠道提供登记原始字节摘要。`lockedAt/expiresAt/observedAt` 为 UTC 秒。每批最多 1000 题、文件 32 MiB，最多 100 批。超限重分批并重新冻结 |
| 执行 | 运行器只解析获准的 `actorRef、queryRef`，记录真实检索、拒绝、出站与调用回执。禁止访问评分目录 | 按 runner 中顺序及每份 manifest 的 count 切分。运行结果整包封存后，复核人按预先登记的摘要和截止时间统一解盲。不得按首批结果调参或重选剩余问题 |

**开发改动。** 在 [v9_annotation_import.py](../../scripts/v9_annotation_import.py) 外新增 `scripts/v9_blind_run.py`（只读运行）与 `scripts/v9_blind_review.py`（保管方复算）。既有严格协议保持原样。复核侧增加独立的 `blind-policy/1`，字段 `configurationInputDigest, comparison, quotas[{format,risk,expectation,minCount}], minByExpectation, forbiddenFamilies, seed, currency, priceRevision, maxCalls, maxMicros, stopOwner, acceptedBy, expiresAt`。policy 只保存基础配置摘要，再按 `digest([configurationInputDigest,digest(policy)])` 固定 registry.configuration，避免循环引用。comparison 固定为 `DOCUMENT、EXPANSION、SEMANTIC、RULE_RETRIEVAL` 之一。前三项使用现有冻结器。新增的 RULE_RETRIEVAL 仅由新复核器生成独立版本的不含答案的运行清单 `blind-runner/1`，复用已有计划的身份、授权、批次、评审和隔离校验，不把该值传入旧冻结器。策略中的 forbiddenFamilies 由保管人维护，只写禁止进入 BLIND 的开发族引用，绝不交运行器。`minimumBlind` 是每种预期类别的统一下限，设为 75 不能保证可答题达到 150。冻结前与解盲前各验一次配额。样本缺层、不可比或泄漏整组 HOLD。

### 执行到解盲

1. 先用 `DOCUMENT` 比较 v8 与候选的文档级前三名。仅双方都提供逐句来源时，另开 `EXPANSION` 或 `SEMANTIC`，分别验证父文展开或语义切片。前者两臂初始命中必须相同。I08 规则补检另开 `blind-policy/1` 中的对照项，登记唯一变化为补检策略，分别用 `v9_evaluation.py quality` 原协议做证据对比（保留 manifest，并将 `rows[caseId][side]` 映射为该侧 result）、由新复核器验证实际策略、配额、双人评分和费用。不得把新实验名填入现有枚举，也不能用已有三种对照的通过结果代替。冷、热与重复计时另存，禁止把同一题计成多个独立样本。
2. 按 `(runId,caseId,side,attempt)` 保存一次尝试和原调用号。基于冻结 seed 在文档族内交替两臂先后次序，各用独立会话及缓存，固定权威资料、权限、预算和候选上限。并发初值 1。出站前再次验授权、问题与证据传输许可，按最高费用及次数在正式计量方预留。超时保留原号查账。预算未知、授权变化或泄漏立即停组，未发题保留 UNSENT。禁止向真实业务写入。
3. 输出严格使用 `runner, manifest, observedAt, rows`，前两者取 [digest](../../scripts/v9_evaluation.py) 对运行清单、对应评分计划的规范化摘要，运行器从 runner.manifests 取得后者。每个题号恰有 `active/candidate`，逐侧交 `access, decision, modelRequests, emitted, result, configuration, initialHits, bills`。拒绝题零命中、零引用、零模型请求和零受保护输出。无答案必须有允许读取的证明且无答案事实。依赖不可用、超时、解析失败单列，不转成功拒答。每次模型请求都有唯一 `receipt,micros`，币种在策略锁定。
4. 复核人验整包摘要、题号全集、时限、访问和独立账单，再执行 `--compare`。人工复核附表按 `caseId,side` 固定关键主张、正确性、引用和业务终态，复核时隐藏两侧实际名称。必要事实、金额、例外或引用错误逐题列出。使用独立工单结果核每解决成本。没有实际解决任务时仅报每题费用，不能用正确题数替代解决数。
5. 原评分器任何失败都保留。新增主指标分母为全部冻结的可答题，分子为回答正确且每个关键主张都有正确出处的题数。候选减基线，按文档族整组成对有放回抽样 2000 次，每次重算分子分母，取差值的 2.5% 与 97.5% 分位。无有效分母、区间含零或不满足预设最低覆盖时不扩大试点。300 题中的可答题若为 150 道，净增 4 道仅 2.67 个百分点，净增 5 道为 3.33 个百分点，仍须过误拒、成本和关键题门槛。

| 专项反例 | 必须观察到 |
| --- | --- |
| I08-1 · R6.1 | 将同源修订放入 DEV 和 BLIND、两个账号映射同一人、裁决早于第二票，均在交运行器前被拒。单独构造 149/75/75 验证独立配额检查 |
| I08-2 · R6.2 | 删除候选一题、改初始命中、复用费用回执或伪造 DENY 后仍有出站，全部阻断。两侧未交齐不发布子集成绩 |
| I08-3 · R6.2 | 精确金额但是错误页、例外漏引、可答误拒、访问中撤权、预算不足逐项重放。关键题零回退。失败题获准后进入开发集，下一版使用未见盲集 |

## 候选证据和失效规则

**R8.1。** 保留 [review 的固定契约](../../scripts/v9_readiness.py)。拟增独立复算步骤，在外部登记之前完成下表核对，不能把脚本的 `OFFLINE`、`SYNTHETIC` 或 `PACKAGING` 结果改名后传给 review。

| 核对层 | 本批新增要求 |
| --- | --- |
| 制品与输入 | `artifactManifest` 指向实际制品清单，额外纳入授权仓提交、SDK、服务镜像、两侧迁移、模型与提示版本。`inputManifest` 绑定每项完整的输入与必测用例清单。不要给现有严格 JSON 增加未定义字段 |
| 原始运行 | 对应运行号、观察时间、环境、目标、驱动、预期用例 ID、逐条结果、替身、错误和未决操作。逐项对齐预期与实测集合，重复、缺测试、跳过、未复核的替身均不得送审。单靠 `tests > 0` 不证明全量执行 |
| 独立复核 | 保管方用原始记录重新计算汇总、关联制品和范围，生成结果摘要与有效期，登记实际运行。候选不自发批准。签认人经当前组织身份核实，业务、权限、运维三人分别确认同一候选摘要 |
| 失效 | 组织或授权变化重验 R1、R2、受影响的管理动作、恢复与质量题。制品变化先重做 R0 与 R4，再重验依赖路径。模型或题单变化重做 R6 和相关 R7。恢复介质或硬件变化重做 R5、R7。禁止在旧候选下替换文件 |

固定集合为 R0 隔离，R1 和 R2 各隔离与组织，R3 隔离、组织与目标，R4 目标，R5 隔离与异地，R6 企业，R7 目标，共 13 组。每组独立运行号和结果文件，绑定同一候选。`review` 只核对登记、文件与结构，独立来源和实际身份由外部保管及审批系统负责。任何缺口均不得送审。全部齐备也仅能 `eligibleForReview=true`，`productionDecision=HOLD` 保持不变。

### R4、R5、R7 后续联验接口

- **R4** 将治理库原版本升级和知识任务库 V15 追加迁移分别测试。验证空库、重复部署、DDL 中断、迁移器与运行时驱动差异、缺字段启动失败、关闭开关的兼容版本无法处理已绑定任务。先停旧写入者再恢复领取，验证旧进程迟到会在最终写入处被拒绝。
- **R5** 恢复清单纳入组织同步覆盖点、执行绑定、未决外写、隔离修订、审批与审计投递进度。异地恢复时从外部确认最高纪元和独占权，补齐备份后删除、撤权及审批撤销。旧执行引用一律重新核验。核对第一次正确读及第一次应拒请求，任一失败保持停读。
- **R7** 容量明细新增各阶段授权等待、超时、续租余量、批次重核次数、归档积压及模型在途预留。沿用 [容量复算](../../scripts/v9_evaluation.py)，原 schema 外的字段独立保存。要求并行重建时在线延迟达标、两向连续处理速率均能消化新增量，至少三次独立窗口有完整冻结、峰值、追平和费用数据。缺目标许可不启动压测。

## 验收用例

以下编号用于下一轮测试和原始明细。用例与 [F01–F14](READINESS_DESIGN.md#验收矩阵) 交叉复用，不能替换已有必检项。每个拒绝用例配同条件可通过的对照。每例保留运行号、用例号、前置版本、注入点、实际决定、外写次数、登记和目录前后值、外部读取结果与受控回执引用。断点由可控时钟和同步屏障触发，不能只靠等待固定秒数。

| 编号 | 输入或故障 | 预期及独立观测 |
| --- | --- | --- |
| R0.1-01 | 三仓中只换授权服务镜像，或交换两份截止时间相同的观测 | 制品或来源摘要不符，禁止沿用旧结果 |
| R1.1-01 | 把 `unit/a_manual` 与 `unit_a/manual` 放在首页和末页，再加入尾空格、大小写及孤立关系 | 同键整组隔离，孤立关系单列，总量平账，输出无身份明文 |
| R1.1-02 | 缺页、撤权探针超时、部门树多父、版本覆盖人不同于原所有者 | 分别判断缺证、不可用、关系冲突及合法覆盖。不能凭当前任务覆盖历史归属 |
| R1.2-01 | 隔离前保留会话、命中缓存与旧访问引用，隔离后再读、下载、分享及重试 | 全部拒绝或明确封闭对应入口，非目标对照仍可用。不能证明时停止该分区 |
| R2.1-01 | 调用方错误、商业凭据、旧意图、目标换租户、同部门重新入职、权威源缺序 | 无可用绑定或决定。商业接口原成功样本仍通过 |
| R2.1-02 | 同键并发、签发成功响应丢失、相同请求号换内容 | 只有一份有效绑定和一条任务。冲突无副作用，重查不延长有效期 |
| R2.2-01 | 上传后在向量写入与授权间调岗，失租后接管 | 复核拒绝，准备快照保留，旧部门新增关系为零，新版本在登记、目录和外部查询均不可见 |
| R2.2-02 | 关系已写后调岗、登记已写后进程退出、目录成功响应丢失 | 分段读回直接关系、业务版本和投影，未决时阻断普通重试，无重复 owner 或跨代发布 |
| R2.2-03 | 预留后 SQL 超时，原 worker 延迟返回，新 worker 已接管 | 核销与提交只可一方成功，原 worker 不得更新。自动及手动恢复都保留原任务和版本 |
| R2.2-04 | 审核发布更换发布人、同步源停用或变更修订、伪造内部头、改走旧同步入口 | 拒绝新写及删除。真实网关请求验证，不能只测直接调用 Java 方法 |
| R3.1-01 | 申请人自批、审批撤回、预审计未确认、旧进程迟到 | 目标状态未变化，无解封，事件可追溯。紧急停读仍可执行 |
| R3.1-02 | 目录已提交，操作账未回写，独立存储离线后恢复 | 原操作生效一次，先查回执再补账，归档连续无缺号，拒绝提前删除 |
| R6.1-01 | 同一原件跨批进入 DEV 和 BLIND、双人同账号、真值事后修改 | 导入或解盲阻断，保留争议和原始记录 |
| R6.2-01 | 同金额异键、跨页漏例外、无答案、全拒绝、模型输出前撤权 | 逐题复算能发现错误，拒绝题无内容外发，无权输出为零。权限变化另记不可比 |
| R6.2-02 | 模型修订漂移、超时无账单、预算只够一次但并发请求两次 | 停止不合规调用，未确认费用不归零，只有成功预留者能发出请求 |
| R8.1-01 | 少一组范围、少一条必测用例、自报企业结果、审计过期、同人多角色 | 原始集合核对或独立登记复核拒绝送审，生产维持 HOLD |

**建议新增测试位置。** 授权仓以 `GovernanceExecutionControllerTest`、`InternalContextServiceTest` 和 `DepartmentSyncServiceTest` 为兼容对照，另测知识契约。平台扩展 `ExecutionIdentityV9Test`、`JdbcIngestionContentDedupTest`、`PreparedIngestionRecoveryTest`、`ManagedEvidenceWorkerV9Test` 和真实网关集成测试。Ai-Infra 复用 [历史](../../tests/v9_history.py)、[操作](../../tests/v9_operations.py)、[评测](../../tests/v9_evaluation.py)、[证据](../../tests/v9_readiness.py)测试，新增跨仓编排，保留原始用例号到脱敏结果的映射。对实际运行的服务和仍用替身的依赖分别列明。
