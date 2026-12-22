# 企业 AI 应用与推理治理联动方案及详细设计

2026-12-22 · 契约 v1 · 目标设计。实施证据按 [项目进度](../CODEX_PROGRESS.md) 中的「企业 AI 联动」核对。本文的发布步骤不表示已启用真实渠道。

## GPT 文本推理配置

联动部署统一使用 GPT-4.1。Java 和 AgentScope 按原逻辑别名选择租户项目，向网关提交的 model 固定为 gpt-4.1。网关只接受当前项目、密钥分桶和已发布部署完全一致的型号。该机制不授予新的模型权限，也不会自动改写任何发布。向量、重排、图像和语音使用各自的专用模型。

1. 先更新网关。仅在 NEXUS_LIVE=1 且 NEXUS_PROVIDER=openai 的正式工作区开放显式型号。对每把已授权的应用密钥查询 GET /v1/models，确认返回 gpt-4.1。旧网关或其他模型项目不会列出此型号。该检查无需生成内容。
2. 使用 [Java 联动配置](https://github.com/lirji/langchain4j-platform/blob/07fe271/docs/平台工程/nexus-integration.md) 依次叠加 docker-compose.yml、docker-compose.nexus.yml、docker-compose.nexus-gpt.yml，搭配 [AgentScope 固定型号](https://github.com/lirji/platform-agentscope/blob/6b5c7ec/docs/nexus.md) 并排空旧任务。保留原有项目密钥隔离，供应商凭据只交给网关。
3. 指定型号时禁止 X-Nexus-Route=auto。实际发布不匹配返回 403 model_binding_mismatch。不要改发逻辑别名绕过错误。若后续有意切换到 gpt-4.1-mini，须同时匹配项目发布和应用配置。普通别名与原灰度流程保持兼容。

### GPT 生成复验

型号发现只验证密钥与项目发布的绑定。应用能否生成回答，还取决于供应商额度和请求权限。以下步骤适用于本机研发环境，所有生成请求只使用合成问题。

1. 运行 `scripts/docker-openai verify-release --json`、`scripts/nexus cutover 30 --gate` 和 `scripts/nexus doctor --deep`。分别查看制品、可用性和账本差异。原生与 Docker 备用库独立记账。核实差异来源，保留原账和审计，禁止为通过检查而拷贝账本或切换预算归属。
2. 确认供应商额度、已发生费用和本次授权的剩余预算。先给对话客户端签发一把短时项目密钥，设定单键费用上限，等待双节点确认。通过两个节点和入口核对型号。经入口发送一次固定型号的短流式请求，关闭重试和缓存。记录项目、请求号、版本、结束状态和用量。
3. 若网关返回 `429 upstream_rate_limited`，先停发。此状态只说明上游返回了 429。供应商若报告 `insufficient_quota`，须先恢复额度。不要循环重试、替换出口或改走其他模型。没有用量的预留按待核处理，结算以供应商账单为准。
4. 首笔成功后，再分应用验证工作流 JSON、知识问答、数据分析、评测、旧版 Agent 与 AgentScope 工具选择。每个应用使用独立密钥，所有密钥上限合计不得超过剩余预算。测试工具只核对名称和参数，禁止执行真实订单操作。
5. 在撤销前用原密钥查询 `GET /v1/requests/{id}`，核对用量和状态，并验证另一把密钥无法读取。异常退出也要撤销全部本次签发的密钥。等待策略同步，逐节点确认旧密钥查询型号返回 401。重新检查预留、账本和账单，记录未确认项。完成真实应用双跑和质量门禁前保持现有业务流量不变。

## 1. 目标与边界

以客服查询售后政策、查询订单、生成带来源的答复为贯穿场景。一次用户操作应能追到每笔推理、候选版本与费用。模型替换前用同一批业务问题对照，退化可回退，旧应用继续运行。既有 LiteLLM 路径保持默认。新增选择只在调用前生效，超时后绝不跨出口重发。

| 服务 | 权威数据与写入点 | 依赖与限制 |
|---|---|---|
| Casdoor、auth-platform | 登录身份、组织成员和资源关系 | 沿用既有应用注册与授权，不按同名用户合并，不扩大 MONITOR |
| Java edge、conversation、knowledge | 业务用户、部门、历史、检索权限、引用、应用用量与 Token 日限额 | 保留内部 JWT，文档检索每次复核权限 |
| Python AgentScope | 任务步骤、工具执行、重规划、任务级上限 | 从 RunContext 取身份，共用 Java 预留协议，工具副作用不回放 |
| Nexus Go | 项目鉴权、限额、推理调度、请求状态 | 只使用控制面已发布渠道。供应商凭据留在服务端 |
| Nexus control、PostgreSQL | 项目密钥、版本、账单、计费预留和用量 | 供应商发票为结算依据，Java 估算不重复扣费 |
| eval-service | 业务双跑、检索和质量报告 | 评测专用身份、项目、合成数据，与线上流量分离 |

~~~mermaid
flowchart LR
  IAM[Casdoor 与中央授权] --> Edge
  IAM --> Admin[Nexus 控制台]
  Edge --> Java[对话与检索]
  Edge --> Agent[AgentScope]
  Agent -->|领域工具| Java
  Java -->|项目密钥| Go[Nexus 推理]
  Agent -->|项目密钥| Go
  Java -->|保留的模型能力| LiteLLM
  Agent -->|未迁移实例| LiteLLM
  Admin --> Control[控制面]
  Go <-->|策略与用量| Control
  Go --> Pool[云渠道或本地推理池]
  Eval[业务评测] -->|基线和候选业务实例| Edge
  Eval -.质量证据.-> Admin
~~~

## 2. 路由、凭据与隔离

每个应用部署单元按可信 tenantId 解析项目号和项目密钥。应用名由服务配置固定，不能读取外部自报租户、项目或模型地址。不同应用可为同一租户配置不同项目。独立 Secret 注入，使用完整租户标识精确匹配，未映射或撤销时拒绝。切换期通过实例与授权租户选择迁移范围。旧实例仍走 LiteLLM。Java 保留 ChatModelDecorator、计量监听器和流式回调，Python 通过模型工厂接入，模型调用前固定身份，异步流不重读线程身份。

| 请求 | 来源及约束 |
|---|---|
| Authorization | Bearer 项目密钥。登录令牌和内部 JWT 不传给模型 |
| X-Expected-Project | 服务端配置的正整数。与密钥项目不符返回 403 |
| traceparent | 传播真实 W3C 上下文。一次业务可有多个推理子跨度 |
| Idempotency-Key | 每次独立模型调用一个随机 UUID。同一步骤结果未知保留原键 |
| model | 逻辑别名，最终部署由本项目发布版本决定。拒绝直接指定上游地址或跨项目模型 |
| user | 可选非授权归因，避免真实姓名等个人数据。上下游只保留必要的脱敏标识 |

轮换先签发新密钥，等待快照同步，切新请求，旧键保留到在途调用核对结束再撤销。紧急撤销优先于可用性。不同组织的登录会话独立复核。控制台跳转只带项目号和请求 ID，目标重新授权，不带密钥、正文或 JWT。

## 3. 模型协议和迁移矩阵

以 [OpenAPI](openapi.yaml) 为公开契约。POST /v1/chat/completions 继续严格校验。支持普通 JSON 和 SSE，usage 独立帧、取消、缺 DONE 均需测试。temperature 取 0 至 2，top_p 取 0 至 1，显式 0 和省略可区分。JSON 对象与 schema、函数定义和选择、工具响应都保留原语义。未知参数和不支持的模型能力提前拒绝。参数影响幂等指纹，扩展请求关闭答案缓存。对 schema 和工具参数也做输入筛查、大小限制和预算估算。工具仅由应用执行，网关无执行业务工具权限。

| 用途 | 建议别名 | 迁移条件 |
|---|---|---|
| 对话和 RAG | nexus-chat、chat-default、chat-standard | 系统提示、流式用量、预算与历史隔离 |
| 分类、规划、评审 | chat-fast、chat-reasoning、chat-judge | 按用途绑定项目和发布策略，验证实际模型与版本，别名本身不保证档次 |
| 视觉、向量、重排、语音 | vision-default、embedding-default、rerank-default、音频模型 | 校验消息格式、维度、计费单位与供应商许可。未验证的端点保留原路径 |
| 本地推理 | Ollama、vLLM、SGLang | 通过已登记本地渠道，校验就绪、容量和模型一致性 |

长输入预算先扣系统指令、当前问题、工具定义和输出额度，再按召回顺序选取完整证据块、裁剪旧历史，不截断工具调用对或越过授权。服务端保留请求体与项目上下文硬上限。缺少足够空间明确拒绝。切换 embedding 维度或模型须新建索引、双读对照后再切换，旧索引保留到回滚窗口结束。

## 4. 计量和故障语义

1. 业务操作保存 tenant、app、user、department、runId 和步骤。Java 预留模式下按日、租户、operationId 原子准入。Python 并行步骤共享任务预算，调用前预留上界，重规划与恢复不重置已用量。用量未知保守保留。
2. Go 按密钥、项目、模型版本执行独立的费用预留和限流。通过 trace、X-Request-Id、X-Nexus-Model、X-Route-Revision 关联工作台记录。业务估算和项目结算分列。缺失计量保留未知。日对账先按 UTC 区间统一时间，再按项目、实际模型和用量类别汇总。重试和缓存命中单独核对。
3. 400/401/403/404 视为契约或权限失败，429 拒绝并暴露限流，409 返回原请求编号。客户端禁用模型自动重试。连接中断、5xx 或丢失响应使用原密钥查询 GET /v1/requests/{id} 或 /v1/requests/by-key。未确认不重发，重复占位不重放正文。已开始的流关闭后不拼接第二次生成。取消向上游传播，不能由此推定零费用。
4. 只记关联元数据和低基数指标。提示词、工具参数、凭据、检索内容和供应商原始错误不进日志。追踪采样不能替代用量账本。

## 5. RAG、Agent、评测与发布

知识库权威留在业务侧。私有文档、订单、个人历史及工具请求禁用跨用户答案缓存。公共 FAQ 只有在无个性化、知识版本、授权范围及模型策略一致时才可复用。按相同知识快照比较 topK 3、5、8 和动态预算，观察 Recall@k、引用命中、忠实度、延迟、Token 及成功任务成本。模型级联与基础设施自动路由只启用一层。

客服样本覆盖可见政策、跨租户不可见文档、只读查单、无结果、调用取消、模型拒绝和格式错误。基线与候选分别走业务 HTTP 接口，独立会话和测试数据，禁止重放写工具。eval-service 用专用短期凭据调用业务入口，检索评测与生成评测分开。双跑检查通过率、引用、工具结果、SQL 标量、首字延迟、P95、每成功任务成本和未知用量。样本不足、权限串读、基线缺失或不明费用不得扩大流量。Shadow 的 /internal/conversation/generate 与 OpenAI 协议分别适配。

灰度前选独立项目和多把密钥，验证稳定组和候选组实际版本。按项目和密钥桶分配，单密钥不能代表请求百分比。使用现有 revisions 的 expected 和 idem，保留人工扩大流量。质量退化由运维复核回退，故障回退沿用现有窗口，回退产生更高版本。不得根据评测结果自动修改生产路由。

## 6. 资源池与容量

交互 SSE 优先首字延迟，长 RAG 按上下文预算限制并发，Agent 按任务共享上限。批量向量、评测和摘要使用独立项目及有界后台队列。每个资源池约束最小与最大副本、GPU 型号、显存、并发、排队超时和冷却期。调度依据服务端配置，用户无法自升优先级。复用 cluster 的控制器与 worker，不在指标缺失时缩容。本地同模型副本才允许故障替代，私有内容不得自动切到云端。CPU 模拟验证扩缩与隔离，真实 GPU 显存、吞吐、故障域另取硬件证据。

## 7. 实施顺序、验收与回退

| 阶段 | 改动与验收 | 回退 |
|---|---|---|
| A | 沙箱、Go 协议、Java 对话与流式。真实客户端跨仓验证响应、usage、错误码、超限、租户错配 | 先切回旧实例，保留账本 |
| B | 密钥映射、追踪、幂等、计量、工作台追查。双租户、并发、撤销和断流验证 | 停用新路由，不清预留 |
| C | Python、工具、结构化输出、RAG、评测门禁与灰度。重放合成客服样本，核对副作用与实际版本 | 停止候选，恢复稳定发布 |
| D | 多模态、向量、重排、语音、本地资源池与调度。按能力独立验收，核对计量与压力隔离 | 单项恢复旧端点，保留旧索引 |

交付顺序为兼容生产者、默认关闭的消费者、隔离联调、分组启用。已有 Compose 与本机工作区不自动换版。沙箱覆盖协议，独立 PostgreSQL 覆盖预留与回执，供应商收费、GPU 和生产发布需对应资源与授权。未满足时在进度记录逐项列出，不把替身结果当成生产验收。

## 8. 接入与复验手册

消费者配置见 [Java 与 Compose](https://github.com/lirji/langchain4j-platform/blob/b59e7b2/docs/平台工程/nexus-integration.md) 和 [AgentScope](https://github.com/lirji/platform-agentscope/blob/6b5c7ec/docs/nexus.md)。三个仓库保留原目录结构，或用 LANGCHAIN_PROJECT、AGENTSCOPE_PROJECT 指定检出目录。准备 JDK 21、Maven、Go、uv 和已同步的 Python 开发依赖。

~~~sh
scripts/test-business
python3 -B tests/business_gateway.py
python3 -B tests/business_gate.py
python3 -B cluster/test_plan.py
scripts/ci
~~~

第一项启用随机回环沙箱。真实 Java 客户端、对话控制器、计量监听器、向量、重排、视觉、语音和 Python SDK 访问本机 Go 网关。知识命中用固定样本，工作台测试捕获 Redis 写入，推理引擎与控制面用替身。scripts/ci 单独验证临时 PostgreSQL 的预留、结算、权限、账单、灰度及故障恢复。两组测试不能证明生产厂商能力。

### 8.1 入口与限额

应用挂载独立的只读 TSV，每行依次为租户、项目号、项目密钥、可选别名，列间为制表符。每个项目先查询 GET /v1/models 并验证期望身份。绑定错配必须拒绝。保持旧 LiteLLM 实例可用，将隔离租户定向到候选应用。不要在全体用户共用的实例上只为少量租户挂载映射。

- 文本请求体最多 64 KiB。正式 OpenAI 工作区消息数最多 32，NEXUS_MAX_INPUT_BYTES 默认 16384，上限 61440。NEXUS_MAX_OUTPUT_TOKENS 默认 2048，上限 4096。还须满足项目和模型限制。工具或格式约束计入上下文。不允许自动拆开工具历史或复用结构化答案。现有云厂商冒烟约束继续生效。
- 专用部署使用 vision-default、embedding-default、rerank-default、asr-default、tts-default。沙箱登记时加 mock- 前缀，客户端始终使用逻辑别名。真实专用端点沿用本机项目 1 的 vllm 或 sglang 出口，NEXUS_PROVIDER 必须匹配，分别只连接回环 19112、19113。各能力可分实例部署，后端须实测支持相应路径与响应格式。未授权任何新的公网出口。
- 图像限一张 PNG、JPEG 或 WebP data URI，转写为 multipart。两者整包上限 8 MiB。向量最多 64 条、8192 维，重排最多 128 条。合成返回音频。专用请求拒绝不适用的检查、脱敏、模板与缓存策略。先核准独立项目权限和数据范围。转写、合成、重排缺少可信 Token 单位时保留未知，不按零费用放行。
- NEXUS_BACKGROUND_PROJECTS 为运维配置的逗号分隔项目编号。评测与索引项目进入后台队列，有交互和后台竞争时每三次交互给后台一次机会。长输入和专用请求按现有长任务规则排队。
- python3 -B cluster/business_pool.py < pool.json 根据当前并发、冷却时间、实测显存和配额输出容量及 Kubernetes 清单。输入样例见 [单池回归](../cluster/test_plan.py) 中的 test_business_pool。权重和镜像替换为已核验摘要。预检按最大副本加一滚动余量。只输出计划，不自动创建资源。实机部署还需确认设备类型、调度位置、就绪探测、模型支持及延迟。

### 8.2 业务发布门禁

先固定测试租户、业务版本、知识快照与两组预期模型，不从实际回执反推目标。业务方运行一次 live 双跑，将原始返回保存为 report.json。manifest.json 的 runId 取报告编号，其余字段来自预期发布和授权来源。以下是合成示例。

~~~json
{
  "runId": "11111111-1111-4111-8111-111111111111",
  "oracle": {"project": 11, "revision": 2, "model": "mock-stable", "allowedSources": ["nexus-customer-source.md#0"]},
  "candidate": {"project": 12, "revision": 3, "model": "mock-candidate", "allowedSources": ["nexus-customer-source.md#0"]}
}
~~~

在工作区外新建受限目录 proof，按 oracle、candidate 分子目录。使用各组已授权的只读接口导出，不在目录保存令牌、完整控制台快照或未脱敏日志。

1. 对每条结果的 workspaceTrace 调用 GET /chat/workspace/traces/{workspaceTrace}，将模型事件数组保存为 {workspaceTrace}.json。
2. 每个 inferenceRequest 对应 GET /admin/v1/projects/{project}?view=USAGE&trace={inferenceRequest}。只保存含 usage 数组的对象到 {inferenceRequest}.json。多次模型调用都要保留。尚未结算等回执补齐后再核对。
3. 知识发布把两个目标的 POST /eval/retrieval 返回分别存为 retrieval-3.json、retrieval-5.json、retrieval-8.json。每组同一标注与可见来源，加入不可见来源做隔离反例。使用不重名的测试文档，displayName#index 不能替代真实授权。
4. 执行下方命令。纯生成发布可省略 --rag。已有聚合文件时可省略 --exports，每组直接提供 events 与 usage 两个数组。只有合成样本时不得据此放量。

~~~sh
python3 -B scripts/business_gate.py report.json manifest.json --exports proof --rag proof --minimum 5
~~~

HOLD 返回非零状态。检查双跑结果、逐笔费用、输入输出 Token、实际版本、每成功任务成本、业务 P95 和首内容帧 P95。非流式首内容帧是收到完整响应的时间。检索比较 Recall 和 MRR，拒绝越界、来源缺失与排名退化。通过只输出 REVIEW。由有权限的发布者复核授权、引用、工具结果、账单与流量分布，使用现有灰度和回退入口。出现不明费用时按原项目和原幂等键查单，禁止重放。所有证据保留在对应受控环境。

### 8.3 无供应商额度时的离线双跑

在 Ai-Infra 根目录运行 `scripts/test-business-replay`。需要 JDK 21、Go 和本地 Maven 依赖缓存。命令离线打包 conversation-service、knowledge-service 和 eval-service。Java 项目路径可用 LANGCHAIN_PROJECT 指定，使用 b59e7b2 或包含该修复的版本。默认无需项目密钥、供应商密钥、数据库或 Docker。标准输出为汇总 JSON，日志在标准错误。执行失败返回非零状态。

1. 基线和候选各用独立 JVM、随机回环端口、测试租户、对话记忆、内存索引和临时目录。另一个 JVM 用 Java 双跑器经 HTTP 在每端执行退款、发货城市、换货凭证、客服时间、快递五题。客服套件用 `responseTextPath` 选取 `$.reply`。逐题核对回答和引用，保留原始结构断言。
2. 每组通过 DocumentService 写入八份可见文档，以及其他租户的同名退款文档和当前租户的归档文档。先确认两份干扰文档能在各自的分区检索到，再检查限定查询、无结果和正常查询。以文档 ID、名称、类目和可见性核对所有命中。KnowledgeQueryService 使用中文关键词和内存哈希向量，沙箱权重分别为 1 和 0.1。这个设置只适用于合成数据，未调整实际业务权重。
3. 回放沿用原问题，每题独立标注 `nexus-题号.md#0`。三档检索各需返回恰好 3、5、8 个不同的可见来源，逐题重算召回和首个正确结果的排名倒数。回答须引用对应文档，只比较两组是否一致会漏掉两组同时错引。真实环境 8.2 的单文档样例保持原标注。
4. 两组运行同版 Java 代码，分别命中测试项目 11 和 12。Go 测试进程检查 GPT 请求格式，用内存实现从注入的文档块抽取答案。应用计量监听器的 Redis 写入由测试接收器捕获。网关停服后读取终态回执，核对请求号、项目、发布版本、模型、结果和计量。每个字符计一个模拟单位，输入和输出分别按每百万单位 2 和 8 美元演算。firstCaseMs、remainingMaxMs 和 P95 分别保留首题耗时、其余四题最大耗时和全量分位数。五个样本的 P95 等于最大值，受进程预热影响。

### 8.4 七个文本服务的离线配置检查

执行 `scripts/test-business-replay --profiles`。需另备 Docker Compose CLI 和已有开发依赖的 AgentScope 项目，可用 AGENTSCOPE_PROJECT 指定。脚本仅调用 `docker compose config` 解析三层文件，使用私有临时目录中的合成映射。各客户端分别加载解析出的配置和对应的应用配置，不启动常驻服务。

- 六个 Java 客户端覆盖对话流式输出、工作流和评测的 JSON、知识文本、分析和旧版 Agent 的同步回答。AgentScope 只验证一次工具选择的名称和参数，不执行业务工具。
- 使用七个独立测试项目 21 至 27，版本 121 至 127。检查实际请求使用 GPT-4.1、输出上限为 48、回执项目与版本匹配、请求号不重复。测试传输只将请求体发送至随机回环模拟服务，不转发授权头。另用 `python3 -B tests/business_gateway.py` 检查各项目的身份和型号错配被拒绝。
- 两条命令均只输出 SANDBOX 结论。回放报告的 mode 固定为 sandbox，发布门禁拒绝该模式。临时文件和进程随命令结束回收。不验证完整部署、外部鉴权、真实模型、账单或生产性能，不改变工作区发布、授权和账本。
