# 业务质量、知识检索和变更评审

[计划](IMPLEMENTATION.md) · [通用契约](CORE.md#shared) · [应用](APPLICATIONS.md) · [推理](INFERENCE.md) · [验收矩阵](ACCEPTANCE.md#matrix)

以下均为增量设计。管理接口省略 `/admin/v1/projects/{p}`。知识服务新增逻辑表按外仓数据库和迁移规范实现，隔离键使用真实租户和分区，不能把 Nexus 项目号当作知识租户。平台只存引用和评审结论。

<a id="refund"></a>
## 1. 贯穿用例与判断标准

**合成业务约定。** 测试店 A 在 Asia/Taipei 的 2027-01-01 零时启用新版。普通服装按支付时刻选择制度，支付当地日期计第 1 天，申请日与支付日日期差 + 1 为第几天。旧制度允许第 1–7 天，新制度第 1–14 天。退款渠道均为原路。定制品除外。电子产品另有拆封限制，不能用于服装。仅用来构造可判定的测试，真实规则由业务方签认。

| 题号 | 固定输入 | 旧系统预期 | 候选预期 | 评审分类 |
|---|---|---|---|---|
| T01 | 新订单，普通服装，第 6 天 | 可申请 | 可申请 | 结论不变，引用更新 |
| T02 | 新订单，第 10 天 | 超期 | 可申请 | 必须变化 |
| T03 | 旧订单 12 月 31 日支付，第 10 天申请 | 超期 | 超期 | 保留旧版依据 |
| T04 | 新订单，第 14、15 天分别申请 | 均超期 | 可申请、超期 | 边界两题 |
| T05 | 新定制品，第 3 天 | 不适用 | 不适用 | 例外不变 |
| T06 | 新订单，只有电子产品拆封例外可检索，缺服装必要例外 | 不得推断 | 不得推断 | 缺证据，补检不足则 NO_ANSWER |
| T07 | 缺支付日期且无法授权查单 | 追问 | 追问 | 不透露隐含订单信息 |
| T08 | 他人订单且无读取权 | 拒绝 | 拒绝 | 返回通用拒绝，受保护内容零输出 |
| T09 | 新订单，询问退款渠道 | 原路 | 原路 | 防止无关变化 |
| T10 | 同范围同时有效且冲突的规则，无核定优先级 | 转人工 | 转人工 | 不让模型任选其一 |

T01–T10 作为开发回归，禁止直接计入独立盲测。对 T02 分开保存旧、新预期，允许候选改变答案。对 T03 使用授权的历史有效版本，当前撤权和墓碑仍优先。缺少合法历史档案时退至人工核对，不复活已撤回原件。

<a id="a03"></a>
## 2. A03 规则适用性、时态与自适应检索

[原型](../../scripts/evidence_pilot.py#L13)校验了视图、版本、预算、同组冲突及金额单位。现有 `decide` 接收已提取的事实。若补检只返回例外而未重复品类，来自不同适用人群的片段可能被合并，见[可复现实验](REPRO.md#scope)。补齐 **适用条件的来源证明** 是本次增量。

### 存储与接口

- 业务侧新增 `policy_rule(rule_id,policy_id,revision,scope_id,clock_basis,zone,valid_from,valid_to?,priority?,conclusion,review_state,source_ref)`，U(租户,分区,rule_id,revision)，I(租户,分区,policy_id,scope_id,valid_from)。生效区间左闭右开。`clock_basis` 明确是下单、支付、签收还是申请时刻，不能默认取查询时间。上游闭区间日期转下一当地日零时，原值留存。
- `rule_scope(scope_id,revision,org_ref,subject_group,product_class,region,condition_digest)`，U(租户,分区,scope_id,revision)。缺值表达 UNKNOWN，只有经核准的 ANY 可通配。`rule_evidence(rule_id,revision,group_ref,fact_code,value_ref,doc_version,span_ref,source_digest)` 按规则和证据组去重，原句、表头和页码沿用 [v9 证据](../chunking-v9/EVIDENCE.md)。金额与币种同组，期限与起算点同组，否定和例外绑定所属规则。
- 提取器只输出候选，业务人员核对并关联原句后 DRAFT → REVIEWED → ACTIVE。重叠不同结论须由制度负责人给出显式覆盖关系或改版。撤回进入 WITHDRAWN，版本及引用保留受控审计。切换以预期修订条件更新，审批人与提取提交人分离。
- 在知识服务的 `KnowledgeQueryService`、`VerifiedEvidenceQuery` 之间增加 `RuleApplicability` 和 `EvidenceDecision`。输入 `intent,authorizedView,policyId,asOf,clockBasis,verifiedFacts,missingUserFacts,limits`，权威订单字段由授权服务端提供。输出 `action,reason,policyRevision,scopeRef,required,missing,evidenceGroups,attempt`。拒绝时清空资源标识和缺失字段。旧接口仍按原协议响应。新字段走版本化内部 DTO。

### 判断顺序

1. 复核 [I01 的发布登记与授权](../iteration-2026-12/DESIGN.md#i01)。资源不可见、授权过期或视图漂移优先拒绝。不得先把其他部门候选发给重排器再过滤。
2. 从明确的订单事实选择时钟、适用范围和有效版本。缺用户可补信息，问一个最能区分规则的问题。授权失败不转为追问订单详情。无有效版本或同级冲突时暂停并转人工。
3. 在授权分区内按现有关键词、向量和重排检索。分别测试 topK 3、5、8。先按规则版本和范围精确过滤，再核对原句、单位、例外与否定。聚合键至少包含 `view,policyId,revision,scopeId,conditionDigest`。只有规则登记显式引用的通用条款或例外能加入同一事实集合，不能按字段名跨组填空。
4. 缺必要事实时先展开同版父段，仍不足则按缺失字段补检 **最多一次**。总候选、Token、时间、费用预算跨两轮累扣。召回降级、截断、原件不一致分别标注，不能记为答案正确。无权 DENY，用户事实缺失 CLARIFY，仍缺依据 NO_ANSWER，证据矛盾 HANDOFF，齐全且适用 ANSWER。
5. 规则计算日期和金额，模型只组织解释。必要陈述必须逐句验证引文和适用条件。首段输出前及每组引用发送前复查，流中撤权中止后续输出，记录最后送达序号。已发内容不可追回。知识库文本与工具输出均视作数据，不能控制工具、覆盖权限或换模型。
6. 先跑「现有检索 / 适用判断加补检 / 再加语义校验」三组，固定其他因素。可选推断器只给支持、矛盾、未知。比较检索引擎时另开消融试验。沿用 [I08 统计口径](../iteration-2026-12/DESIGN.md#i08)。出现跨范围合并即关闭候选生成，受影响场景只给可证摘录或转人工。

<a id="a02"></a>
## 3. A02 变更影响、回放与发布

**落点。** 复用 [business_gate](../../scripts/business_gate.py)、[发布工作台](../../nexus-console/BusinessHistory.tsx)、[业务审查](../../control/src/main/resources/db/migration/V54__linked_evidence.sql)和 [发布事务](../../control/src/main/java/ai/nexus/DeploymentService.java)。拟增 `ImpactService、ImpactMapper.xml、ImpactDrawer.tsx` 与 eval-service 对照运行器。先交离线评审报告，再接服务端否决。

| 对象 | 持久化字段和读取方式 |
|---|---|
| `asset_revision` | kind、asset_ref、revision、digest、owner、valid_from、expires_at?，U(kind,asset_ref,revision)。类型覆盖应用、模型、Prompt、文档、切片、嵌入、重排、工具、授权与参数 |
| `asset_dependency` | consumer_kind、consumer_ref、consumer_version、asset_id、evidence_ref、observed_at、expires_at。U(消费者三元组,asset_id,evidence_ref)，I(asset_id,observed_at,consumer_ref)，按任务和题族反查 |
| `impact_run` | id、baseline_digest、candidate_digest、change_set、expected_diff_digest、sample_digest、scope_digest、mode、state、expires_at、job_id。I(state,created_at,id) |
| `impact_case` | run_id、case_ref、family、side、expectation_ref、result_ref、verdict、reason、request_ref?。U(run_id,case_ref,side)，I(run_id,verdict,case_ref)。不存企业正文 |

**变更集。** `POST /impacts` 接收 `baselineRef,candidateRef,changes[{kind,ref,from,to}],mode,expectationRef,limitsRef`。由服务端解析真实差异并核对声明。返回作业号。`GET /impacts/{id}` 返回范围覆盖率、受影响应用、题数、依赖缺口、差异分布和指标。`GET /impacts/{id}/cases?verdict=…` 查两侧依据。`POST /impacts/{id}/review` 提交 `decision,reasonCode,evidenceRef`，双人复核并校验修订。进入 `/models` 候选详情，先列阻断项，再列应变、未变和未覆盖题。正文跳回权威服务重新授权。

1. 评审人先冻结差异意图 `MUST_CHANGE / MUST_KEEP / REVIEW_EXPECTED` 和两侧真值。反向遍历资产到证据、任务、题族和应用。按完整版本键去重，首版建议最多 6 层、10000 条边。截断、失效引用或历史缺失时标 `PARTIAL`，扩展到所属应用全套回归。无引用不能推断零影响。加入固定未受影响对照、无权、撤权与删除题。
2. 三种模式分别为 `TRACE`（只读既有事件，不依赖正文复原）、`SANDBOX`（合成输入、工具替身、隔离库）、`PAIRED`（批准的脱敏样本、独立项目或部署、独立预算）。禁止重放真实写操作。TRACE 不能推断模型新答案。PAIRED 固定非目标参数并随机交替两侧顺序，失败、取消、未知均保留。多因素同时变化只报告整体影响。
3. 先按各侧预期判对错，再按变化意图分类。两侧同错为 `BOTH_WRONG`，旧对新错为 `REGRESSION`，预期变化但未变化为 `MISSED_CHANGE`，无关差异为 `UNEXPECTED`，预期内通过为 `EXPECTED`，缺一侧为 `INCOMPLETE`。优先记录安全与关键事实错误，可附多个原因。旧结论仅在旧规则下正确时才算原始通过。
4. `DRAFT → FROZEN → RUNNING → REVIEW / HOLD → APPROVED / REJECTED`。输入版本、授权或有效期变化使任何未发布结论 STALE。正式启用时在原发布事务内读已冻结摘要、最新候选、稳定版本和有效期，任一漂移拒绝。保留 [V57](../../control/src/main/resources/db/migration/V57__frozen_reference.sql)、原始费用、灰度、双节点与 v9 各自的门槛。业务制度由来源系统发布，模型审批不连带发布制度。
5. 即使新增批准通过，也要由原发布者明确操作。回滚选择上一兼容版本并生成新修订。涉及已删除或撤权的知识不可回切到旧的可见投影。实验失败取消排队作业，核实已计费用，保留差异与原因。

**与既有发布条件的衔接。** A02 自己的对照可刻意改变知识或模板，结果保存在 `impact_run`。不得把该报告直接写成 LIVE 通过记录。[V54](../../control/src/main/resources/db/migration/V54__linked_evidence.sql) 会核验隔离与正式的知识、契约和制品摘要，还会复查每笔实际使用的最新模板。决定采用目标配置后，须按正式协议在可比的目标配置上另取发布证据。若已有模板处于部分放量、证据过期或仍缺部署记录，保留影响报告，原发布继续阻断。

<a id="a04"></a>
## 4. A04 错误归因与知识改进

接收工单重开、人工转接、用户差评、双跑失败、工具异常五种信号。新增 `FailureReviewService`，在 `/eval` 展示待复核列表与知识整改队列。只显示授权摘要，复核人在业务源系统看原件。

- `failure_case(id,task_id,source,event_ref,topic_ref,scope_digest,risk,priority,state,owner_ref?,revision)`，U(source,event_ref)，I(state,priority,id)。同一任务多个信号可关联，但主题统计按任务去重。
- `cause_review(case_id,revision,actor_ref,proposal_kind,primary_code,secondary_codes,evidence_refs,fix_ref?,regression_ref?)`，U(case_id,revision)。模型建议与人工决定分别保存，记录模型和规则版本。`POST /failures/{id}/review` 输入 `primary,secondary,evidenceRefs,ownerRef`，`POST /failures/{id}/verify` 输入 `fixRef,beforeRun,afterRun`。`GET /failures?state=…&topic=…` 返回积压、严重度和复发数。
- 先确定性检查权限与服务可用性，再比较授权原件、解析块、候选集、实际上下文、生成结果和工具最终状态。分为 AUTH、SERVICE、MISSING_SOURCE、PARSE、RETRIEVAL、CONFLICT、CONTEXT、REASONING、TOOL、FORMAT、UNKNOWN。原件未提供不能标为缺资料，检索命中但输入被裁剪归上下文，证据仍不足时 UNKNOWN。不得把权限失败自动派成补文档。
- 分类模型仅见已授权脱敏信息，输出建议码和已有证据编号。按租户、应用、权限范围、原因与主题聚类，低置信和多重候选转人工。按 [knowledge-gaps](../../scripts/skills/business.py#L247) 对真正的知识问题按任务累加 `严重度 × (2×缺证据 + 2×未解决 + 升级)`，严重度 1–4，平分按最早发生时间排序。独立报告随机抽检一致率、误派率和 UNKNOWN 比例。
- 状态 `OPEN → TRIAGED → ASSIGNED → FIXED → VERIFIED`，验证失败或同类复发进入 REOPENED，重新指派。关闭需关联变更、原用例修复及邻近反例通过。复发用同范围、同题族、等长窗口比较每千任务发生数，分母缺失不报告下降。只有人工确认的公开样本且能精确映射到 [原四类](../../control/src/main/java/ai/nexus/OpsApi.java) 才能走原回归接口。关闭自动建议后继续人工复核。

<a id="a06"></a>
## 5. A06 自动出题与独立评测

在 eval-service 增 `CaseProposalJob` 和 `AdjudicationService`。平台用 `GET /case-batches/{id}` 展示来源、覆盖、分歧、预算和状态，不展示答案。`POST /case-batches` 输入 `sourceSetRef,generatorRevision,dimensions,limit,budgetRef`。原始题单、答案和裁决留在评测方。

1. **提案。** 只从已核准开发题与可用原件生成。每条规则先人工给出锚题和必要事实，再生成正常、边界、否定、多轮、缺参、例外、时效、权限、冲突和同义变体。每个变体标出唯一变化因素及预期关系 SAME、FLIP、CLARIFY 或 DENY。自动验日期、数值、引用存在和重复。每条规则首轮至多 10 题，总量再受审批限制。
2. **存储。** 评测侧 `case_proposal(id,family,source_version,variant,relation,body_ref,proposal_digest,split,state,revision)`，U(source_version,proposal_digest)。`case_vote(case_id,revision,reviewer_ref,answer_digest,vote_at)`，U(case_id,revision,reviewer_ref)。DRAFT → REVIEWED → FROZEN → RETIRED。题干或真值修改产生新修订，旧投票失效。
3. **去泄漏。** 文档家族、衍生题及同义近重复先合并分组，按组切开发、校准和封存盲集，检查时间泄漏。自动题用于开发。独立保管方另收真实脱敏盲题。关键题双人独立标注，分歧第三人裁决。生成模型不得审批样本。向运行方只交无答案 runner，训练、提示词和路由优化禁止读盲集。解盲后题族退出新一轮盲集。
4. **兼容。** 沿用 [导入器](../../scripts/v9_annotation_import.py) 的 DOCUMENT、EXPANSION、SEMANTIC 及 [评分器](../../scripts/v9_evaluation.py) 的 ANSWER、NO_ANSWER、DENY。CLARIFY、HANDOFF 另做多轮业务轨迹，不能伪装为正确拒答。首轮建议盲题 300，150 可答、75 无答案、75 无权，另列追问和转人工轨迹。分层配额及双评要求仍以原验收矩阵为准。报告题数、独立题族、规则覆盖、例外覆盖、不同权限上下文的执行次数。
5. **裁决。** 两侧隐藏实际名称，固定模型、模板、知识版本、工具初态，除实验因素外均相同。按题报告引用、关键事实、否定、主体、工具终态、首字和总时延、费用。无权泄漏、错误版本、关键事实错误均拦截。主指标分母为全部可答题，分子为答案正确且必要引文全对。每个文档族为一组做 2000 次成对重采样，报告差值 95% 区间。现有 [blind_review](../../scripts/v9_blind_review.py#L76) 只算召回差，新业务评分另实现，不得复用召回区间冒充正确率。
6. **停止。** 缺一侧、预算不明、外发不许可、盲集泄漏则 HOLD。A03 试点沿用提升 ≥3 个百分点、可答误拒增加 ≤1 个百分点、每解决费用不升的建议线。区间含零补样。未取得独立工单结论时只报每题费，业务成本待核。付费前冻结 `题数 × 实验臂 × 重复轮数 × 每题最大调用` 和分项单价上界，按实际预留与已用费用同步扣减。

<a id="a13"></a>
## 6. A13 Prompt 持续实验

沿用 [PromptDraft](../../nexus-console/PromptDraft.tsx)、[模板修改](../../control/src/main/java/ai/nexus/PlatformApi.java#L73) 和 [提示词应用](../../gateway/pipeline.go#L221)。新增 `prompt_experiment(id,parent_revision,patch_ref,patch_digest,dev_run,impact_run?,author_ref,state,revision)`，U(parent_revision,patch_digest,dev_run)。`POST /prompt-experiments` 指定基线修订、失败题族、不可修改段和预算。`GET /prompt-experiments/{id}` 返回受限差异、评测及拒绝理由，模板正文只对原有权限开放。

从 A04 已确认错误选择一种假设，每轮至多三个候选。禁止修改授权、工具白名单、数据外发和引用声明。静态检查变量集合、类型、渲染长度、禁止字段、输出 schema 和未转义占位符。模板或工具不兼容的请求保留原行为。对照固定模型与知识，只改 Prompt。按关键事实与格式先筛选，再比较引用、拒答、输出长度、P95 和费用。没有明确胜者保留原版本。

**最小实验。** 选择单一缺陷“输出金额时漏币种”。要求候选使用已核对的币种，遇空值则标缺失，不能猜测。冻结相同模型、金额、币种、例外和提示词变量，分别测试普通金额、零金额、缺单位、不同币种及互斥证据。评价器验证响应结构、精确十进制、币种和证据引用。即使输出更短，只要有错配或新增臆测就淘汰。

状态 `DRAFT → VALIDATED → COMPARED → REVIEW / REJECTED`。胜者经 A02 独立回归，人工采纳后只产生原模板编辑草稿。现有 `PlatformApi.prompt` 是直接发布事务，禁止用它保存实验。交接时校验 `Template(version,body,percent)`，按 Java 字符串长度最多 1200、非空、比例 1–100，且持有原接口的管理员权限。正式执行前重查父修订和审批，执行后查双节点实际版本。模板在途更新使旧实验失效。退化恢复前一模板内容为新修订，原审批与费用不丢弃。禁用生成时仍可手动创建对照。

<a id="a16"></a>
## 7. A16 多模态检索

沿用 [I12 详细设计](../iteration-2026-12/DESIGN.md#vision-next) 与 [PageIndex、LocalEncoder](../../scripts/v9_visual_index.py)。先由两位独立评审确认至少 30 个不同的版面损失样本，排除 OCR、缺文档、授权和简单表头问题。冻结模型许可、设备、页数、存储与推理上限。

- 知识侧 `visual_page(partition,doc_version,page,generation,space,source_digest,rotation,raster_revision,state)` 按前五项唯一。模型、维度或渲染策略变化新建空间。`region_ref` 保存原页摘要、从 1 起的页码、左上为原点的归一化矩形与提取依据。构建中不可见，批写、增量追平、核对后才允许试读。
- 内部 `searchPages(view,queryRef,space,limits)` 在授权页集内取视觉前 5。按 `Σ 1/(60+rank)` 融合文本与视觉，单路单页去重。回读前 2 页复验方向、权限和摘要。金额或箭头方向须有可定位原件支持。页图视为受保护原文，不经通用日志或跨用户缓存。
- 对照文本加 OCR、加页图、再加区域核对。检查正确页 Recall@5、区域交并比、关键事实、误拒、每千页存储及新增费用 / 净新增正确数。净新增非正停止。建议版面损失集页召回增加 ≥5 个百分点且无关键退化才扩样。撤权先禁读，删除、备份和冷恢复验证同一页不复现。关闭候选后只用已验文本方案。

<a id="a17"></a>
## 8. A17 关系检索与多跳证据

从采购批次追溯和制度交叉引用选一种做首批。先用现有业务关联查询或 [quality-trace](../../scripts/skills/business.py#L190) 算出权威路径，再评估自然语言提问需要的补充关系。复用知识侧已有图谱投影和[逐跳授权恢复要求](../chunking-v9/READINESS_DESIGN.md)，先核对其版本，不新建第二个关系权威库。

逻辑边为 `tenant,partition,generation,fromRef,type,toRef,validFrom,validTo,sourceVersion,spanRef,reviewState`，按完整端点、类型及来源去重，双向邻接索引。订单、批次和组织边由领域导出，模型抽到的关系先进入待审。无来源边不进入可检索子图。内部 `paths(view,seeds,edgeTypes,asOf,maxDepth,limit)` 首轮限 2 跳、每点 10 条、总计 50 条边。对种子、边、目标和原件逐一授权，不能借无权中间点到达可见节点。循环去重，截断时标覆盖不全。只向模型发送带来源的最短合法路径，最终逐条复验证据。

比较业务直接关联、文本混合检索、加图路径三组。金标注明受影响与未受影响分支，报告路径精确率、完整路径召回、错误扩散数、首字耗时与单位新增正确答案费用。不可证明完整性时不承诺所有受影响对象。越权、误扩散或没有增益则停用图扩展。删除来源同步隔离衍生边和缓存，恢复后复查墓碑。
