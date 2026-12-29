# 共享技术契约、业务任务和成本

[实施计划](IMPLEMENTATION.md) · [质量设计](QUALITY.md) · [应用与 Agent](APPLICATIONS.md) · [推理与算力](INFERENCE.md) · [验收](ACCEPTANCE.md)

<a id="shared"></a>
## 1. 数据归属与请求路径

本篇为 A01–A20 的增量设计。`已有` 指基线可定位的契约，`拟增` 只表示将来的开发目标。所有新功能先以关闭状态交付。开发分支按功能拆迁移、服务、调用方和测试，无需同时创建所有模块。

```mermaid
flowchart LR
  Client["应用与 SDK"] -->|推理| Go["Go 推理网关"]
  Go -->|策略、预留、终态| Control["Java 控制面"]
  Go --> Models["获准推理部署"]
  Client --> App["工单、会话和 Agent"]
  App --> KB["知识服务与 IAM"]
  App --> Domain["订单和工作流"]
  Domain --> Export["受限元数据导出"]
  App --> Export
  Control --> Ledger["权威用量与结算"]
  Ledger --> Export
  Export --> Import["控制面离线作业"]
  Import --> Views["PostgreSQL 任务与实验投影"]
  UI["React 控制台"] --> Edge["管理网关"]
  Edge --> Control
  Control --> Views
```

| 来源 | 只允许其决定的事实 | 下游保存与使用 |
|---|---|---|
| auth-platform、应用身份 | 组织成员、资源关系、授权修订、使用目的 | 当前操作按可信主体实时校验，历史修订只解释当时决策 |
| 工单、订单、工作流 | 工单创建、转人工、结单、重开、业务写入结果 | 控制面存受限引用与状态。生成成功或工具返回 200 均不能代替结单 |
| LangChain4j 会话与知识服务 | 原文、文档登记、有效代际、检索与引用 | 保存不透明引用、适用版本和原因码，点击原文由知识服务重新授权 |
| AgentScope | 计划、操作号、工具版本、确认与执行观察 | 工具结果再与领域回执核对，平台只读，不派发业务动作 |
| Go、控制面 | 占位与模型调用、决策、计量、预留及结算 | `requestId` 对账，决策缺失单列。业务侧估算不重复计费 |
| eval-service、人工裁决人 | 题单、真值和实验结果 | 控制面保留摘要、差异、来源和有效期，原始题目留在受限评测区 |

共享 Java 21、Spring Boot、MyBatis-Plus 与 PostgreSQL，新增 SQL 放在 `control/src/main/resources/mapper/` 下的 Mapper XML。基线最新迁移为 [V57](../../control/src/main/resources/db/migration/V57__frozen_reference.sql)，落地时取下一个空号，补表和每列中文注释。新业务类、公共方法和关键并发分支写中文意图注释。Go 推理路径不增加同步工单、分析库或评测服务依赖。沿用原有事件投递通道，首版可用文件导入完成，不新增消息队列或工作流引擎。

### 贯穿示例与标识

一个工单 T42 可有两次 Agent 运行、多个步骤和多笔请求。业务端在调用前持久化 `taskRef → runRef → stepRef → operationRef`，项目凭据留在调用方。原始业务键映射保留在业务侧。平台分配 `taskId` UUID，唯一业务键为 `(tenantRef,app,taskRef)`，首版仅单项目。跨项目任务待核，不把别的项目账单展示在当前项目。`traceId` 只定位跨度，不能充当任务号、幂等键或授权凭据。

- `operationRef` 表示一次操作意图，`attempt` 从 1 起。只有明确允许的新尝试才能增加序号。拒绝从丢响应推断失败。网络重投保持原操作号和原调用键。
- 用 `(project,requestId)` 回查用量，再按 I07 的请求唯一绑定归属一张工单。自动摘要、重排、嵌入、生成和验证调用分别登记，第三方没有计量时保留缺口。
- `eventId` 在登记来源内唯一。`streamRef` 是单一写者拥有的有序对象，如一个运行或工具操作。事件序号与导出页序号、工单修订分开。并行分支以依赖关系排序，时间戳不决定先后。

### 通用存储规则

下文的逻辑表默认带 `project integer`、`created_at timestamptz`，租户由授权映射锁定。`id` 默认 UUID，`ref` 为受限文本 1–128 个 UTF-8 字节，`revision` 为正 bigint，时间存 UTC，摘要为小写 SHA-256，枚举用稳定字符串加检查约束。文中 `U(...)` 表示唯一键，`I(...)` 表示查询索引，除明确全局唯一项外都以前缀 project 隔离。跨表引用带项目复合外键。所有按项目查询都在 SQL 中限制范围。只有明确可空字段或待核数据可空，零、缺失和未知分别建模。

**迁移包**按来源批次与绑定 → 任务和工具观察 → 费用窗口 → 评测依赖与归因 → 技能与诊断 → 推理实验依次扩展。每包先建兼容表，生产大表增索引先在等量副本查锁时长、执行计划及回填开销。回填按稳定键每页最多 500，进度同批提交，断点可重入。缺失原始来源的旧记录标 `LEGACY_UNLINKED`。逐日核对主键双向差集、笔数、金额和最大修订后开放新视图。关闭开关保留表和旧查询，不覆盖旧历史。

### 管理接口、权限与作业

以下路径均相对 `/admin/v1/projects/{p}`，各篇另注的推理或外仓接口除外。新增管理写请求带现有 `X-Nexus: console`、会话、`Idempotency-Key` 和 `expectedRevision`，创建修订期望值为 0。首版仅在受信配置登记的项目、应用和主体范围启用。建立 `feature_grant(subject_ref,app,action,valid_until,revision)`，U(主体,应用,动作)，仅允许在既有权限内进一步收窄。研发合成环境走隔离种子，正式授权由既有身份治理流程提供。未登记默认拒绝。

| 操作 | 必需的原授权与额外限制 |
|---|---|
| 任务、时间线、知识改进 | WORKSPACE 加 `TASK_READ` 或 `CASE_REVIEW`。原文、个人历史、订单另由来源判权。任务响应移除金额 |
| 费用、ROI、逐笔核账 | BILLING 加 `COST_READ`。独立查询，财务身份不自动获得任务正文或故障日志 |
| 指标与诊断 | 复用 `monitor` 的项目检查并加 `OPS_EXPLAIN`。费用与工作区内容分别要求对应授权，缺权时不调工具 |
| 实验、技能试用 | WORKSPACE 加 `EVAL_RUN` 或 `SKILL_RUN`，再次校验数据用途、模型出口与预算。审批人另有 `REVIEW`，不得为作者 |
| 发布 | 继续按原 MODEL_PUBLISH、预检及服务端事务。新增结果只可阻止晋级或提交复核，不能自行批准 |
| 导入、执行器 | 单独的作业身份与受限目录。禁止浏览器指定导入路径、目标 URL 或直接投递执行命令 |

[Control](../../control/src/main/java/ai/nexus/Control.java#L54) 现有角色匹配只覆盖特定路径，新增费用和监控 GET 要逐条配置，再由 [AuthorizationService](../../control/src/main/java/ai/nexus/AuthorizationService.java) 精确复核。不能扩大整个通配路径。写操作先按固定顺序锁项目授权范围、命令、目标资源，核对当前主体和有效期。远程授权在短事务外进行，提交前核对授权修订，执行前再次复查。校验不可用时停止相关操作。

- 列表请求支持 `from,to,limit,cursor`。UTC 左闭右开，默认 1 天，最长 31 天，默认 20、最大 50 条。游标为服务端随机句柄，有效期建议 10 分钟，绑定主体、项目、过滤摘要、查询水位和最后排序键。切项目或授权变化立即失效。返回 `items,nextCursor,asOf,complete,reasonCodes`。运行中资源带 `revision`。
- 新增 `command_receipt(actor_ref,operation,idem,body_digest,target_id,state,revision)`，U(主体,动作,幂等键)。指纹覆盖项目、资源、操作、期望修订和规范化请求。重投先重新判权，同号同内容返回原受限结果，异值 409。异步创建作业和凭证同事务，返回 202 与 `jobId`。同步读取 200，输入错误 400，未登录 401，越权 403，授权范围内不存在 404，修订冲突或过期 409，超限 429，依赖不可用 503。沿用现有错误体，新增稳定原因码与中文消息集中定义。HOLD 是可查的业务结论。
- 新增 `analysis_job(id,kind,scope_digest,input_digest,state,revision,lease_epoch,lease_until,deadline,result_ref?,reason_code?)`，I(state,lease_until,id)。`QUEUED → RUNNING → COMPLETED / FAILED / CANCELED / UNKNOWN`。每次领取递增 epoch，提交以状态、修订、epoch 和未过期租约条件更新并检查行数。纯计算可续算。付费或写操作进入 UNKNOWN 仅查单，取得独立终态再补录。取消不释放未知费用。异步结果附 `PASS / HOLD / REVIEW / INCONCLUSIVE` 和逐项原因，与原业务发布枚举隔离。
- 首版建议每项目最多 1 个重型实验，实例并行 2，等待 20，执行前校验项目累计上限和跨实例占用。用数据库槽位和租约限制总量，资源不足返回 429。连接、排队、工具和模型共用绝对截止时间。导入与分析使用独立有界执行器，监控排队年龄、拒绝、租约过期和未知数。失去租约的执行者不能提交。

<a id="a01"></a>
## 2. A01 业务任务、事件接入与时间线

**落点。** 在控制面增加 `TaskImportCommand`、`TaskProjectionService`、`TaskApi`、`TaskMapper.xml`，与 [I07 导入](../iteration-2026-12/DESIGN.md#cost-next) 共用来源登记、任务键和费用绑定。[task_cost_import.py](../../scripts/task_cost_import.py) 严格限定三源与字段，保持原格式。新步骤导出采用独立 `task-steps/1` 包，原包不添加第四个来源。

### 第一次导入要实现的协议

每页一个固定目录 `steps/{pageNo}/`，仅接收 `manifest.json` 和 `events.jsonl`。清单包含 `schema=task-steps/1,source,project,tenantRef,app,mappingRevision,batchId,pageNo,previousDigest,fromExclusive,throughInclusive,cutoff,exportedAt,rows,eventsDigest`。第 1 页的 previousDigest 为 null，起点为 0。后续校验上一页清单原始字节摘要和边界连续性。文件 UTF-8、无 BOM，每行一个紧凑 JSON 且以 LF 结束，按原始字节验摘要。空页用空文件和相同起止位点确认来源已检查到 cutoff。跨语言事件指纹使用相同的字段排序、整数和 UTF-8 编码，解析后拒绝浮点、重复键和未知字段。来源通过独立渠道固定末页摘要、累计条数、截止与最终位点，不能只相信导入包自报。`cutoff` 为源已完整覆盖的 UTC 秒，`exportedAt ≥ cutoff`。不能用最大事件时间替代覆盖水位。

| 步骤 | 合成 T42 到达顺序 | 导入后的可见状态 |
|---|---|---|
| 1 | 来源 orders 交 OPEN v1，登记租户 tenant-a、应用 support、项目 1 | 任务创建，不显示费用和解决结论 |
| 2 | 步骤流 run-42 的序号 1 为父计划 plan-1 STARTED，序号 2 为下方事件 | 时间线出现父子两步，请求号只能作为待核关联 |
| 3 | 序号 3 为 generate-1 SUCCEEDED，序号 4 为 plan-1 SUCCEEDED。模型用量已到，工单未结 | 推理成功，工单仍 OPEN。倒序送第 4 条不能提前结束计划 |
| 4 | 来源 orders 交 TRANSFERRED v2、SOLVED v3。同时收到 gateway 的调用映射和 settlement 的已确认明细 | 已解决且有人工介入，观察期届满前费用结论仍 HOLD |
| 5 | 重放第 2 页同一内容，再追加 REOPENED v4 | 重投不增加次数。重开后旧窗口可查，新窗口待核 |

业务应用在发起模型调用前把 `operationRef` 和真正的 `operation_key UUID` 映射写入受限操作日志。示例中的 op-42 是展示引用。现有三源 LINKS 没有操作键，不能凭步骤序号推断。正式接入由应用另交 `operation-map/1`，字段为 `project,tenantRef,app,taskRef,runRef,stepRef,attempt,operationRef,operationKey,requestId?,mappingRevision,evidenceRef`，复用步骤批次的清单与来源复核，独立来源位点。按原操作键和任务映射与 I07 交叉验证，只允许空请求号补为唯一确定值。旧预检数据无此映射时保留小窗结果，操作级关联显示不完整。若同一业务库已有事件导出，生产者随本地事务记录待导出状态，由单独进程分页读取已提交记录。下游 ACK 只能确认导入，不能变更交易状态。

### 步骤事件示例

```json
{
  "schema": "task-step/1",
  "source": "support-app",
  "eventId": "s17",
  "streamRef": "run-42",
  "sequence": 2,
  "tenantRef": "tenant-a",
  "app": "support",
  "project": 1,
  "taskRef": "t42",
  "runRef": "run-42",
  "stepRef": "generate-1",
  "parentRef": "plan-1",
  "operationRef": "op-42",
  "attempt": 1,
  "kind": "INFERENCE",
  "state": "STARTED",
  "occurredAt": 1798502401,
  "mappingRevision": "map-3",
  "refs": {
    "requestId": "00000000-0000-4000-8000-000000000042",
    "promptRevision": 7,
    "policyVersion": "return-v2",
    "authRevision": 27
  }
}
```

示例为流中第二条，第一条须已登记父节点。除 `parentRef` 可为 null、`refs` 中的类型专属字段按事件选填外，其余必填。`occurredAt` 为 UTC 秒，毫秒源另保留原精度。禁止重复键、负序号、未知字段、正文、工具参数或供应商错误。`refs` 用各类型独立 DTO，限制为本节登记的标识。推理模型、实际部署和路由修订最终取决策与用量实录，禁止相信客户端声明。

| 类型 | 必要关联和核验 |
|---|---|
| PLAN、HUMAN | 计划关联 `planRevision`，人工步骤关联 `outcomeEventId`。人工解决由工单事件决定 |
| RETRIEVAL | `viewRef,policyVersion,authRevision,evidenceSetRef`，证据集合由知识服务持有，无权事件不传文档定位 |
| INFERENCE | 分配后记录 `requestId`，可含上例版本信息。未收到编号保留操作映射，原客户端按键查单后追加绑定事件 |
| TOOL | `toolVersion,toolOperationRef`，关联 [tool-observation/1](../../scripts/tool_receipts.py) 及领域回执。状态码适配见 [A12](APPLICATIONS.md#a12) |
| CHECK、SUMMARY | `checkRef` 或 `requestId`，单独记录校验结果与摘要消耗。关联付费验证请求时另建子推理步骤 |

### 持久化与投影

| 拟增关系 | 核心字段和约束 |
|---|---|
| `task_identity` | id、tenant_ref、app、task_ref、mapping_revision、opened_at。全局 U(tenant_ref,app,task_ref)，U(project,id)，I(app,opened_at,id) |
| `step_batch` | source、scope_ref、batch_id、page_no、previous_digest、digest、through、count、received_at。U(source,scope_ref,batch_id)，U(source,scope_ref,page_no) |
| `step_event` | source、event_id、batch_id、task_id、stream_ref、sequence、run_ref、step_ref、parent_ref?、operation_ref、attempt、kind、state、refs、occurred_at、payload_digest。U(source,event_id)，U(source,stream_ref,sequence)，I(task_id,run_ref,step_ref,sequence) |
| `task_step` | task_id、run_ref、step_ref、attempt、parent_ref?、kind、state、started_at、finished_at?、last_sequence、revision、reason_code?。U(task_id,run_ref,step_ref,attempt)，I(task_id,started_at,step_ref) |
| `task_summary` | task_id、outcome_version、business_state、assisted、step_count、unknown_count、last_event_at、coverage、revision。U(task_id)，I(business_state,last_event_at,task_id) |
| `import_issue` | source、batch_ref、reason_code、record_no、digest、state、resolved_by?。只记录行号与受限摘要，I(state,created_at,id) |

1. **先登记。** 从 I07 原始工单清单建立项目和租户映射。未知任务不得由步骤自动创建。导出包用独立固定的来源、范围、页号、前页摘要、本页文件摘要、总量和截止位点核验。每页上限 500 行及 8 MiB，受控目录只读，拒绝符号链接。未提供已审来源或清单时仅允许合成测试。
2. **先验后写。** 在事务外检查结构和摘要。按来源和范围锁连续位点，先判已提交同批，再检查前页、事件号和各流序号。全同重放返回原计数，不重复累加。异值、缺序、父子跨任务、环或过深树拒绝整页，回滚后独立登记异常。建议父节点先到，跨页未到则暂存待补，不推进已确认位点。可独立重送完整页。
3. **状态推进。** `STARTED → SUCCEEDED / FAILED / DENIED / UNKNOWN`，UNKNOWN 仅凭同操作权威查单推进到成功或失败。重试另建 attempt。按任务排序加锁，写入事件、最新投影、来源位点同一事务。异步来源各自推进，跨源汇总取共同已覆盖时间。后到终态通过新事件追加，禁用人工改写历史。审计提交失败不报成功。
4. **查询与恢复。** `GET /tasks?app=…&state=…` 按 `opened_at DESC,id DESC`，`GET /tasks/{taskId}` 返回 `taskId,app,businessState,assisted,revision,coverage,gaps`，`GET /tasks/{taskId}/steps?runRef=…` 逐页返回授权步骤、耗时和引用。投影落后时按已核对位点展示，不重发原调用。可在临时表按序重建并比对摘要后替换。单条详情按受限 ID 批量查，不逐节点远程查询。
5. **控制台。** 在 [请求记录](../../nexus-console/Navigation.tsx) 增任务视图，按应用、结果、时间定位。详情按运行展开时间线，并行步骤并列，标明等待、首字、总耗时、人工处理和未核实。工具执行与工单结果分别显示，费用另发授权查询。无绑定显示“未关联”，禁止显示虚构的零费用。优先在基线关闭 `tasks.read` 时走旧请求页。

### 跨仓交接时的最小验收

```mermaid
sequenceDiagram
  participant B as 业务应用
  participant G as Go 网关
  participant O as 工单系统
  participant C as 控制面作业
  participant R as 任务详情
  O->>C: 创建任务与 OPEN v1
  B->>B: 保存任务、操作和幂等键
  B->>G: 提交一次推理
  G--xB: 上游已处理但调用方丢失响应
  B->>G: 按原键查询
  G-->>B: 请求号与用量状态
  B->>C: 补充操作映射与未交付标记
  O->>C: 转人工 v2 和解决 v3
  C->>C: 关联步骤、用量、独立明细
  R->>C: 读取已授权任务
  C-->>R: 人工解决、推理未交付、核账进度
```

为区分推理执行和用户交付，应用在 `INFERENCE` 的 `refs` 另传 `delivery=DELIVERED / PARTIAL / NOT_DELIVERED / UNKNOWN`，未提供按 UNKNOWN。查询原请求仅补充推理终态。业务侧确有交付记录时才能确认 DELIVERED。任务摘要同时返回 `delivery`。上图应得到如下任务详情，禁止把丢响应映射为“用户收到答复”。

```json
{
  "taskId": "00000000-0000-4000-8000-000000000142",
  "app": "support",
  "businessState": "SOLVED",
  "assisted": true,
  "delivery": "NOT_DELIVERED",
  "revision": 3,
  "coverage": {"knownSteps": 2, "unknownSteps": 0, "linkedRequests": 1},
  "gaps": []
}
```

`revision` 是当前读模型修订，与工单源版本分别推进。`gaps` 只反映当前身份可见范围的完整性。无财务权时不能暗示账单是否存在。多次回答分别在步骤保留交付标记，任务摘要取应用明确标记的最终答复步骤，无法确认时返回 UNKNOWN。时间线的“再次核对”只重新读取已到达的记录，不提供直接重放能力。

<a id="a05"></a>
## 3. A05 独立解决、账务与业务价值

**开发顺序。** 先按 [I07 费用窗口](../iteration-2026-12/DESIGN.md#cost-next) 实现 `task_import_batch、task_outcome_event、task_request_link、cost_window` 和对应离线命令。`task_identity` 在导入 TASKS 时共用。再加 `TaskValueService` 与 `TaskCostMapper.xml` 扩展查询。现有 [小窗重算](../../scripts/task_cost.py#L91) 的 `aiSolved` 表示终态 SOLVED 且未观察到 TRANSFERRED，缺少人工参与的独立证据时标为代理指标。

- 工单依次允许 OPEN → SOLVED / UNSOLVED / TRANSFERRED，TRANSFERRED → SOLVED / UNSOLVED，已结单 → REOPENED → 再处理。重开后保留历史是否介入。按创建窗纳入所有任务，统一截止时间，计入跨日、失败、重试、摘要、验证和未解决费用。同一请求一次归属。不能把重试费用再叠加到总额。
- 新增 `task_handling(task_id,event_ref,actor_kind,seconds,activity,source_revision,evidence_ref)`，U(task_id,event_ref)。来源必须能证明覆盖完整时段。`actor_kind=HUMAN` 有实质处理、存在转人工或人工代答计辅助。仅质检由冻结字典单列。无法判断时记 UNKNOWN。`AI_ONLY` 还要求交付成功、观察期届满、无重开待办及工单独立确认。
- 新增 `value_snapshot(window_id,window_version,definition_revision,cohort_digest,source_digest,ai_only,assisted_solved,reopened,unknown,manual_seconds,infra_nano?,tool_nano?,baseline_nano?,state)`，U(window_id,window_version,definition_revision,source_digest)。金额用 `numeric(38,0)` 纳美元，非美元先分列。人工单价和换算口径仅财务维护，版本入摘要。窗口更正追加新版本，不修改 I07 账本。
- 三源覆盖、观察期、财务证据、绑定和守恒均通过才发布完整费用窗口。人工来源不全仅阻断独立解决及 ROI，保留已核实的 I07 结果。估算、实付、模拟分开，未知费用单列已知下界。零调用须查证来源，首版按 I07 保持待核。

| 输出 | 明确分子与分母 |
|---|---|
| 独立解决率、人工介入率 | AI_ONLY 数 / 全部纳入任务数，发生实质人工介入的任务数 / 全部纳入任务数。另列未知数 |
| 重开率 | 观察期内至少重开一次的任务 / 到达过结单且已观察满期的任务。按任务去重 |
| 每解决费用、自动解决效率 | 窗口全部推理费分别除以最终解决数和 AI_ONLY 数。后一项是整体费用效率，同时列 AI_ONLY 子集自己的直接费用。分母为零返回 null |
| 错误与缓存净影响 | 仅对已复核错误归属返工和新增费用。缓存收益用匹配的未命中基线费用减实际生成、嵌入、存储与纠错增量，缺匹配基线不估收益 |
| 总成本、ROI | 同范围实际成本 = 推理 + 工具 + 自建增量资源 + 人工处理 + 约定分摊。已包含在模型单价里的资源不重复加。净收益 = 同业务量、难度和服务目标的可比基线成本 − 实际成本。ROI = 净收益 / 约定新增投入，投入为零或基线不可信时只报分项 |

沿用拟增 `GET /ops/billing/task-costs` 和 `/lines`，按 `app,start,end,basis,version` 定位。新增 `GET /ops/billing/task-costs/value` 同参，返回 `windowVersion,definitionRevision,coverage,counts,knownUsd,usdPerSolved,usdPerAiOnly,assistedSeconds,roi,reasonCodes`。金额为十进制字符串，比率返回原始计数和小数。点击明细仅给本项目脱敏引用。按应用、模型、部门或用户分组时使用冻结归属，跨模型任务按整单与请求分摊分视图，禁把各组解决数直接相加。小群体明细按授权隐藏。

在 `/billing` 和 `/cost` 分别提供逐笔核对与业务价值趋势。标明时区、费用口径、重开观察期、对照窗口、覆盖率和最后水位。出现归属冲突停止该窗晋级并保留旧版，关闭 `costs.value` 不影响原预算与结算。[四单实验](REPRO.md#cost)给出验收数据。
