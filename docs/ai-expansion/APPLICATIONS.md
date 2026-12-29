# 应用接入、企业技能、记忆和 Agent

[计划](IMPLEMENTATION.md) · [共享数据与权限契约](CORE.md#shared) · [评测](QUALITY.md) · [验收](ACCEPTANCE.md#matrix)

本篇描述拟增范围。Nexus 控制面管理版本、授权范围、观察及评审。业务应用拥有最终用户身份、原始输入和业务动作。原有 [Java 与 AgentScope 联动](../AI_APPLICATION_INTEGRATION.md) 保持兼容。

<a id="a10"></a>
## 1. A10 SDK 和应用接入验收

### 交付物

以 [openapi.yaml](../openapi.yaml)、[可下载客户端](../../nexus-console/Clients.ts) 和 [Go 能力响应](../../gateway/business.go#L289) 为基线。先增加 `sdk/contracts` 合成向量和 `sdk/python` 参考实现，再交 `sdk/java`、`sdk/typescript`。三者共用同一脱敏请求与 SSE 夹具。保留旧调用示例和已有 Java 模型装饰器，禁止重复计量。默认只在服务端使用长期项目密钥，浏览器通过业务后端发请求。

| 方法 | 输入、协议与输出 | 错误语义 |
|---|---|---|
| `discover()` | GET /v1/capabilities，取 id、task、stream、tools、maxBodyBytes、maxUserBytes、maxOutputTokens | 空列表不可用，未知能力视为未验证。按密钥指纹和项目隔离缓存，建议最多 30 秒，撤权立即丢弃 |
| `validate(spec,request)` | 校验模型、项目、能力、UTF-8 字节、输出上限和工具配对，输出缺口清单 | 本地拒绝不发模型请求。服务器始终重验，不能靠客户端声明放宽 |
| `estimate(request,rateRef)` | 通过已有单价版本估计输入、输出上限、额外嵌入及摘要费 | 没有单价返回 UNKNOWN。区分估算、预留和结算 |
| `chat/stream(request,operation)` | POST /v1/chat/completions，带 Authorization、X-Expected-Project、Idempotency-Key 及合法 traceparent。返回内容、请求号、部署、路由版本及已知 usage | 一次提交，无自动切出口或重试。首字、usage 帧、结束和取消分别记录 |
| `lookup(operation)` | 有请求号用 GET /v1/requests/{id}，否则用原密钥和原幂等键 GET /v1/requests/by-key | 只恢复计量状态，不能补出正文。404、超时、UNCONFIRMED、UNKNOWN 继续待核 |
| `checkMigration(old,new,fixtures)` | 比较当前与目标能力清单，使用本地模拟校验变更，输出 COMPATIBLE、BLOCKED、UNVERIFIED 和差异字段 | 兼容性报告无发布权限，SDK 不创建项目或修改部署 |

**应用声明示例。** 仅在接入工具读取，不把 YAML 作为网关请求体。模型使用新申请的隔离项目别名。`externalModel=false` 要求控制面能证明所选部署允许本地处理，发现接口未提供该事实时阻断外发。

```json
{
  "schema": "app-profile/1",
  "application": "support",
  "model": "nexus-chat",
  "requires": ["chat", "stream"],
  "businessRequires": ["retrieval", "citation"],
  "externalModel": false,
  "maxTaskNanoUsd": 20000000,
  "minCorrectRate": "0.95",
  "contractRevision": "support-1"
}
```

`application_profile(app,revision,digest,capability_set,policy_ref,owner_ref,state)` 按应用修订唯一。`compatibility_run(app,profile_revision,sdk_version,mode,probe_digest,verdict,expires_at)` 按探针和客户端版本索引。拟增 `POST /eligibility/checks` 接收 profileRef、sdkVersion、fixtureDigest，`GET /eligibility/checks/{id}` 返回逐能力证据。授权角色只向范围内应用返回结果，下载示例不得携带真实凭据。检索、引用、外发和业务质量从各自权威系统取证，禁止扩充 `/v1/capabilities` 现有含义。

### 客户端一致性

- 生成随机 UUID 作为每次独立业务调用键，发送前持久化任务映射。请求总期限由应用传入，覆盖排队、连接、读流和结束，查单使用独立有界期限。禁跟随重定向。400、401、403 提示修正，409 回查原号或报告冲突，429 保留限流，断流或 5xx 转查询。即使查得成功，未交付正文仍单列。
- SSE 按 UTF-8 增量解码，以空行划事件，支持分片字符、独立 usage 和空 choices。缺 `[DONE]` 标不完整。取消时关闭流并保留请求引用，不据此宣告零费用。禁拼接第二段生成。按 [固定型号](../../gateway/business.go#L223) 约束拒绝自动换模，扩展请求不叠加不兼容的模板或历史裁剪。
- 在 `/developer` 增接入清单、语言选择、能力差异和受控示例下载。CI 对每种客户端执行同一套 mock 向量，校验请求数、字节和结果语义。按语言独立版本发布，保留上一兼容版和降级矩阵。先提供本地构建产物，公共包发布另行决定。

<a id="a08"></a>
## 2. A08 企业技能目录与业务交付

**现状。** [11 个项目技能](../AGENT_SKILLS.md)已有 CLI、样例、schema 和本地 MCP 白名单。首版把它们封装为受控的只读作业。目录禁止浏览器注册命令、上传可执行代码或动态扩展 MCP 权限。外部数据接入通过业务方受限适配器，规则计算保留在 [business.py](../../scripts/skills/business.py) 与 [engineering.py](../../scripts/skills/engineering.py)。

### 目录与执行协议

- `skill_version(code,revision,artifact_digest,schema_digest,runner_code,effect_class,owner_ref,max_ms,max_bytes,state)`，U(code,revision)。`skill_binding(app,code,revision,purpose,scope_ref,expires_at,enabled)`，U(app,code,purpose)。发布流程 DRAFT → VERIFIED → APPROVED → DISABLED，变更 schema 或执行文件产生新修订。每个绑定独立审批，停版后拒绝新任务，待运行任务执行前重查。
- `skill_run(id,task_id,code,skill_revision,input_ref,input_digest,job_id,output_ref?,finding_count?,result?,cost_ref?)`，I(code,created_at,id)。`GET /skills` 返回已绑定版本和可用范围，`GET /skills/{code}/versions/{version}` 查脱敏 schema 与样例，`POST /skill-runs` 输入 `taskId,code,version,inputRef,purpose`，`GET /skill-runs/{id}` 返回状态、计数、证据和回查入口。
- 受控作业只取服务端登记的文件引用并复核租户与用途，执行前验证摘要。输入限 2 MiB，单一租户、单一口径。启动时固定技能列表，选择预装解释器和白名单入口，通过标准输入传单个 JSON，对每个运行设置隔离临时目录、无网络、CPU、内存、输出和超时上限。拒绝重复键、未知字段和超出 schema 的批量。失败不回显原始输入。
- `pass / review / invalid` 对应 CLI 退出码 0 / 1 / 2。review 是待复核结果，invalid 是输入失败。明细截断时显示完整计数与重查范围。输出仅授权主体可见。AI 可帮助提取候选字段和解释差异，来源确认与确定性核验分开计量。禁用模型后结构化规则仍能运行。

### 每项技能的业务契约

| 技能 | 权威输入 → 输出 | 必测反例与人工责任 |
|---|---|---|
| procurement-match | 采购行、收货行、发票行 → 数量和未税金额差异、在途余额 | 重复发票、跨供应商、币种错、部分验收。采购与财务核实，禁止发起付款 |
| policy-conflict | 已归一主题、范围、日期及结论 → 冲突区间与对应规则 | 生效边界、不同人群、例外优先。制度负责人决定有效规则 |
| bid-response | 条款子项、强制性、文档页码与结论 → 响应矩阵和缺项 | 一个强制点缺失、冲突或证据页无效须拦住完整响应。投标人复核后自行处理 |
| quality-trace | 批次父子关系、缺陷和出货 → 上游与可能影响的下游 | 环、共同祖先、未受影响兄弟分支。质量人员确认处置 |
| knowledge-gaps | 已归类去重工单 → 缺口分与优先级 | 权限或服务失败先排除，负责人确认是否补文档 |
| document-fidelity | 原件块、解析块、边界 → 丢失与改写位置 | 金额、否定、顺序、跨页条件。解析维护人确认 |
| rag-evidence-evaluation | 授权集合、独立金标、命中与引用 → 分层召回 | 越权、未引用单列，业务方另审语义 |
| knowledge-permission-audit | 资源登记、前后访问观测 → 歧义、误放行和撤权残留 | 无撤权前正样本不能算撤权通过，IAM 负责处置 |
| trace-diagnosis | 完整同步跨度树 → 等待与自身耗时 | 重叠子调用、断链、多根，缺证据不定位根因 |
| capacity-benchmark | 分轮并发样本、冻结阈值 → 连续达标档与尾延迟 | 样本不足、缺档、拒绝，运维另验故障域 |
| ai-task-cost | 单币种任务、唯一费用行 → 总费用与每解决费用 | 零解决、重试、未决和同号异值。与 A05 按相同口径双算 |

首批三项各冻结一套输入，可直接运行[实验 E6](REPRO.md#skills)。采购例用 10 件每件 8 元、验收 6 件、开票 7 件 56 元，预期未交 4 件、超开 1 件、行金额相符。制度例用相同范围 1–10 日与 10–15 日的不同结论，闭区间只重合第 10 日。投标例用一个强制项含两个子点，仅一个有已核页码，预期 `mandatoryBlocked=1`。先直接用结构化输入验规则，再增加 AI 提取，逐字段核对遗漏与错配。业务原始单号不进入通用日志，作业结束按保留策略删除临时输入。

<a id="a11"></a>
## 3. A11 企业记忆与遗忘

[当前摘要](../../gateway/adaptive_context.go#L51)使用密钥和会话名划分范围，主动向量召回按密钥隔离。旧研发接口保持原语义，不能用客户端传入的 `user` 或会话名认定最终用户。企业私有记忆由会话服务持有，Go 只接收本次请求批准的上下文。共享密钥场景不启用旧自动召回，禁止按相似用户名迁移历史。

| 类型 | 允许写入者及更新条件 | 过期或纠正 |
|---|---|---|
| 工作记忆 | 当前会话服务，随轮次推进 | 会话结束清理，不能从历史推断新授权 |
| 偏好与个人事实 | 模型仅提取候选，用户明确确认，按事实键版本更新 | 用户可查看、纠正、删除。冲突先询问，旧值及派生摘要失效 |
| 未完成任务 | 业务工作流提供任务引用 | 结单后停止作为活动上下文，重开按新修订读取 |
| 经验与纠错记录 | A04 验证通过、去标识且用途获批 | 规则或工具版本变更重新复核，禁止将其他用户经历直接展示 |
| 组织知识 | 只存知识引用，按 A03 实时授权读取 | 撤权、换版和删除立即阻止召回 |

**外仓数据。** `memory_item(id,tenant,app,subject_ref,scope_ref,type,fact_key,revision,encrypted_ref,source_ref,confidence,auth_revision,state,expires_at)`，U(租户,应用,主体,范围,类型,事实键,修订)，同键仅一条有效值。`memory_dependency(item_id,revision,derived_ref,kind)` 反向索引摘要、向量、缓存与任务资料。`memory_tombstone(scope_ref,item_id,through_revision,deleted_at,source_receipt)` 记录撤回水位，不含正文。保存时长按类型和目的配置，取授权到期与留存上限较早者。未核准持久化只用会话临时上下文。

**外仓用户接口草案。** 在已认证业务会话下提供 `GET /me/memories?type=…`、`POST /me/memories/{id}/confirm`、`POST /me/memories/{id}/correct`、`DELETE /me/memories/{id}`。写入绑定主体、用途、幂等键与旧修订。控制面仅看统计与撤销完成凭据。用户在应用中可展开来源、有效期与待删除状态。正文不得复制到管理控制台。

写入先做敏感字段筛查与来源确认。PENDING → ACTIVE → SUPERSEDED / REVOKED / EXPIRED。修改在短事务内锁定同一事实键、写新版本并同步阻断旧版本读取，异步清理派生对象。检索先按当前可信主体与用途限制候选，再按相关性、确认等级与时间排序，最多取 3 条作为背景。前后复验依赖修订，失效时丢弃整个相关摘要。删除先写墓碑与隔离，再按对象核销物理清理，复查检索和冷恢复。高水位落后时停止使用。关闭企业记忆时不回退到共享密钥记忆。

<a id="a12"></a>
## 4. A12 Agent 计划核验、恢复与评测

执行者沿用 [AgentScope 和工作流](../iteration-2026-12/DESIGN.md#i10)。控制面展示观察，不新增退款等写工具。编排器增加 `PlanValidator`、`RunCheckpoint` 和 `OperationReconciler`。操作冻结格式沿用 [tool_receipts.py](../../scripts/tool_receipts.py)，测试对照见 [tool_receipts 用例](../../tests/tool_receipts.py)。

1. **计划。** `runRef,taskRef,planRevision,deadline,maxSteps,maxReplans,budgetRef,nodes[{id,requires,tool,version,effectClass,inputRef,outputSchema,limit}]`。首版示例上限 12 步、并发 2、重规划 1 次。先拓扑排序并验证必需依赖、类型、白名单、操作可查询性、作用域和预算。参数只引用已核步骤，模型无法指定主体、服务地址、凭据或确认状态。
2. **预算。** 对最坏路径估计调用次数和费用，受任务、项目与并行总额约束，子步骤先原子预留再执行。计划变更保留累计用量和未决预留。只读并行操作各有期限，父步骤不占用同一执行池等待子任务。步骤失败取消未开始依赖，运行中的写入仍要查单。
3. **恢复。** 权威端 `run_checkpoint(tenant,run_ref,revision,plan_digest,completed_refs,pending_ops,spent_ref,lease_epoch,lease_until,state)` 用预期版本与租约条件更新。`tool_operation(operation_ref,task_ref,binding_digest,auth_revision,confirmation_ref?,state,result_ref?)` 操作号唯一，确认票据单次消费。领取时核对当前身份、计划摘要、累计预算和领域回执。过期执行者不能提交。未知操作占用原业务意图，重规划不得绕开。
4. **确认。** 读操作 PROPOSED → DISPATCHED。写操作 PROPOSED → CONFIRMED → DISPATCHED，拒绝进入 DENIED。确认绑定意图、目标、参数摘要、工具版本、主体和权限修订。派发后只能 SUCCEEDED、FAILED 或 UNKNOWN。UNKNOWN 只能按原操作号查领域结果，证实后补录成功或失败。不能查单的写工具不开放。改金额、对象、权限修订必须重新提交授权和确认。补偿为独立业务流程。
5. **监督。** Agent 仅检查结构、来源、步骤间一致性和剩余预算。模型建议重新规划须经过同样的校验。实际不可判、反复缺信息或超限时进入 WAIT_HUMAN。暂停、继续、取消通过原工作流操作，终态、操作号、最后核验时间和下一步在 `GET /tasks/{taskId}/runs/{runRef}` 展示。不得提供重放写工具按钮。
6. **评测。** 每个场景独立重置隔离订单 3 次，覆盖查无、成功、无权、撤权、确认后改参、响应丢失、旧执行者、重复消息、并发接管和预算耗尽。核对用户看到的答复、领域状态与合法副作用次数。报告每轮成功率、三轮全部成功的场景占比、首个失败步骤、未知耗时和人工接管率。一次越权、误写或重复执行即停止。关闭自动规划后只保留查单与人工继续。

<a id="a09"></a>
## 5. A09 可核验的运维助手

[现有六类问答](../../nexus-console/Intelligence.tsx)只在浏览器解析问题，默认保留。新增入口显式选择“分析这组指标”，预览将发送的统计范围，不自动上传已输入问题。首版只给白名单意图和参数，优先确定性解释。获准使用模型时只传去标识证据，计独立运维项目预算。

**接口与存储。** `POST /diagnoses` 输入 `intent,from,to,referenceFrom,referenceTo,modelRef?,incidentRef?`，不允许传 SQL、原始日志或自定义地址。`GET /diagnoses/{id}` 返回 `status,asOf,facts[{id,metric,value,unit,window,sourceRef}],hypotheses[{text,factIds,missing}],actions[{runbookRef,prerequisites}]`。`diagnosis_run(id,intent,scope_digest,snapshot_digest,rule_revision,model_revision?,job_id,expires_at)` 及 `diagnosis_fact(run_id,ordinal,metric,value,unit,source_ref)`，U(run_id,ordinal)。再次读取按每个来源重验，缺权清除相应结果。

| 问题 | 只读数据和计算 | 禁止推断 |
|---|---|---|
| 费用为何变化 | 同时区同长度窗口，先按应用、模型、用途汇总已计价笔数和金额，单列未知。按下述分解定位贡献 | 未完成账期不得断言节省 |
| 延迟/队列 | 结合 [近期诊断](../../scripts/recent.py)、身份池、网关排队、上游首字和完整跨度树，对同一慢请求分段 | 不把多个 P95 直接相加，不把采样缺口当零 |
| 失败与恢复 | 核对告警、部署修订、回退后的独立终态、入口可用性和冻结 SLO | 时间邻近只能列候选原因，不能认定根因 |
| 缓存与 Token | 分层命中、输入输出、嵌入、误命中和主题分布，核对知识版本 | 不能用命中次数直接折算实际收益 |

用 `N` 表示同组已计价请求数、`C` 表示其平均费用。两窗都有数据时费用变化严格分为 `(N1−N0)×C0` 与 `N1×(C1−C0)`。新出现或消失的组单列整组差额，按精确总额核对，舍入尾差单列。进一步按实际单价版本和输入输出拆分，避免重复计算。缺计价只解释已知变动。输出每项陈述必须引用已返回的事实 ID，数值由服务端填充，无法校验则退回固定模板。不得自动改预算、重启、解封、发通知或切流。

用已裁决事故做隐藏结论对照，同一批故障比较原有规则与新增分析的定位时长、首因命中、无据断言和误建议。无权限路径零调用、虚构证据零容忍。无改善保留规则版。未来如需处置，先提交只读预演，包含目标修订、影响和回退计划。另走原有人工变更审批，不给分析服务执行权限。
