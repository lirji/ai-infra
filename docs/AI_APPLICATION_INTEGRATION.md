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

### 8.5 独立服务、任务成本与迟到回执

Java 使用 3d93920 或更新版本，Python 使用 19f033c 或更新版本。在原有三个 Compose 文件之后叠加 Java 仓库的 `deploy/docker-compose.nexus-ledger.yml`。将 NEXUS_EVENT_ROOT 指向预建的受限目录，每个服务名对应一个只允许该进程写入的子目录。NEXUS_CONTEXT_WINDOW 控制发送前的保守输入上限和输出预留，NEXUS_RAG_BYTES 在原检索上限内扣减问题并限制片段。两项默认 0。启用后保留完整当前轮和工具配对，空间不足拒绝请求。

每个操作写一份事件，文件名为操作号。进程只保存必要元数据与身份指纹，按敏感数据设置访问控制和保留期。连接丢失、服务端异常或断流时使用原凭据和幂等键查询一次。已确认的成功用量可以结算原预留，原异常仍返回调用者。迟到回执不会补出正文或重新执行工具。查账进程只读，不会改动余额、补扣或释放历史预留。

~~~sh
python3 -B scripts/business_ledger.py "$NEXUS_EVENT_ROOT" --usage scoped-usage.json
python3 -B scripts/business_ledger.py "$NEXUS_EVENT_ROOT" --control "$NEXUS_CONTROL_URL" --recover "$NEXUS_LOOKUP_FILE"
~~~

第一种方式对比限定本批次的完整 usage 数组，能发现多余账单。第二种方式按事件逐笔 GET，未出现在事件里的账单仍须通过完整导出核对。NEXUS_USAGE_AUTH 为受限的完整 Authorization 头值。NEXUS_LOOKUP_FILE 是操作员维护的 JSON 对象，每个应用名对应 url 和 bindings，分别是网关 /v1 地址和原始 TSV 路径。按租户指纹、步骤别名和项目严格匹配。应用的地址不从事件取得。自动查询只接受 HTTPS 或本机回环，不跟随重定向。密钥已轮换、终态不明、用量缺失、费用未知、请求重复和回答未交付均需复核。

输出 groups 按出站 UTC 日期、租户、部门、用户、任务、服务、别名、项目和发布分组，tasks 按同一身份和任务跨服务、跨午夜汇总。跨服务需传播同一 W3C trace，缺少关联时保留独立调用。费用来自网关 estimated_usd，不能直接当作供应商结算。使用受控批次目录，避免归档期与在途操作混合。

### 8.6 业务双跑与模型发布页

~~~sh
scripts/test-business-replay --profiles --paired
python3 -B scripts/business_gate.py report.json manifest.json --capture "$NEXUS_CONTROL_URL" --rag proof >review.json
~~~

第一条是隔离回放。基线对文档原文编码，候选用业务分词重建独立哈希索引，采用 3000 字节动态检索预算和 8192 的保守窗口。相同合成知识快照、独立会话，检查各题事实与来源、三档召回、授权边界及模拟费用。首轮完整保留，之后交替顺序各跑六轮，另报连续请求 P95。每轮均逐项核验账单。七个 GPT 客户端再走独立项目，计量目录与网关终态须匹配。

第二条沿用 8.2 的真实双跑结果、预期配置与独立检索证据。设置 NEXUS_ORACLE_URL、NEXUS_CANDIDATE_URL 为两个业务入口的根地址，NEXUS_ORACLE_AUTH、NEXUS_CANDIDATE_AUTH 为各自有 usage.read 权限的 Authorization 头值，另设 NEXUS_USAGE_AUTH。凭据由受限环境注入，不写入脚本、报告或命令行。工具仅采集追踪和用量，不代发生成。--capture 与 --exports 互斥，纯文本测试可省略 --rag。

自带的 nexus-customer 合成套件需要五个独立事实短答和各自唯一的授权引用。调用前将测试租户的输出约定设为仅返回事实值及一个 [doc=来源]。额外陈述、拒答、格式错误或两侧同样答错一律暂停复核。其他题集继续使用各自的评分方案。

在模型发布页导入 review.json。文件留在本页，切换身份、项目或离开页面清空。隔离报告仅展示模拟结果。挂载报告期间，HOLD、格式错误、错项目或过期基线不能用于放量，回退保留。跨项目结果只供对照，同一目标项目须重新验证稳定与候选版本。灰度期间须匹配当前两个版本。REVIEW 仍需发布者核查原始证据并显式确认。移除报告可返回原发布流程。本地复核不签名、不授予权限，也不能替代服务端强制审批。

### 8.7 完整服务与专用能力实测

~~~sh
scripts/test-business-stack
scripts/test-business-vectors "$LOCAL_BGE_SNAPSHOT"
scripts/test-business-media
python3 runtime/metal_lab.py --samples 40 --no-save
~~~

- 首条要求本机 Docker Desktop、离线 Maven 与 Go 缓存、Java 21、mysql:8.4.11、redis:7-alpine、eclipse-temurin:21-jre 和 AgentScope 依赖镜像。NEXUS_TEST_AGENT_IMAGE 可覆盖默认的本地镜像，应用代码以只读方式挂载。--reuse 只在已完成本次打包时使用。七个应用及订单服务共用独立的本机回环网络，无宿主端口和外网。执行三套正式迁移，签发本轮独立的测试身份，覆盖双端多轮、会话隔离、租户与匿名拒绝、订单、只读 SQL 标量和写入拦截。核对实际 Agent 步骤、工具结果与最终回答，再核对参与推理的应用事件和网关回执。其他服务通过就绪检查和 8.6 的客户端验证，尚需常驻业务验收。退出时只回收本轮容器与临时数据。
- 向量实验使用本地 bge-small-zh-v1.5 的 safetensors 快照，拒绝外部权重下载和远程代码。在隔离 Python 3.12 环境实测 torch 2.16.0、transformers 4.57.6。经 Go 网关对八份文档和五道题做 512 维编码。反转文档次序，核对余弦排序与独立向量内积。该实验未验证独立交叉编码器。
- 多媒体实验要求 macOS、Swift、Vision、Samantha 语音和 Python 3.12 的 pocketsphinx 5.0.4。内存生成合成标签、输出临时 WAV、回传文件做英文转写，报告词错误率。不使用麦克风、用户图像或云端模型。以上命令均不替代生产视觉问答、中文语音、供应商计费及 GPU 容量验收。

### 8.8 专用 GPU 池复核

在专用空闲节点运行 `python3 cluster/pool_telemetry.py --sample POOL`。同一池的快照、可信服务端负载与 `cluster/business_pool.py` 参数组成输入，通过标准输入交给 `python3 cluster/pool_telemetry.py`。格式及失败样本见 `cluster/test_plan.py` 的 test_pool_evidence。config 沿用原部署、内存与扩缩参数，nodes 和 active 由读数推导。hosts 是采样结果列表，节点名须与 Kubernetes 一致。sku 须与设备标签相符。workers 提供 id、pool、model、制品 digest、Unix 秒 at、ready、active、queued、oldest_ms，timeout_ms 是服务端排队上限。

检查同规格卡、重复设备、最大副本加滚动预留、30 秒新鲜度和队列超时。断采时冻结缩容，载荷过高、同池同制品无可用副本或证据不足均 HOLD。eligible 只用于新请求选址建议，不重试在途请求。输出仅为建议清单，未写入集群。部署前另核对设备插件、资源配额、节点标签、物理故障域、引擎能力、权重和私有数据使用范围。不能从 macOS Metal 算子实验推断 CUDA 集群容量。

## 9. 本机常驻联调与发布核验

### 启动与隔离

常驻环境只用于合成业务数据。沿用 8.7 节的工具和本地镜像，另需在 .local/business-models 下准备以下三个目录。目录及内容不进 Git。

| 目录 | 内容 |
| --- | --- |
| embed | BAAI/bge-small-zh-v1.5 的 7999e1d3359715c523056ef9478215996d62a620 快照，复制实际文件，包含 tokenizer、config、词表和 model.safetensors |
| rank | BAAI/bge-reranker-base 的 2cfc18c9415c912f9d8155881c133215df768a70 快照，包含 tokenizer、config 和 model.safetensors |
| deps | 与镜像架构匹配的 Linux Python 3.12 包。Apple Silicon 可用下列命令准备 |

~~~sh
uv pip install --target .local/business-models/deps --python-version 3.12 \
  --python-platform aarch64-manylinux_2_28 --only-binary :all: \
  torch==2.8.0 transformers==4.57.6 'numpy<2.4'
scripts/test-business-stack up
scripts/test-business-stack verify
scripts/test-business-stack status
~~~

启动时逐份核验权重摘要。七个服务和订单、Redis、MySQL、两个测试网关、文本替身、检索模型与索引入口共用 Docker Desktop 断网命名空间。没有发布端口。临时 JWT 密钥只存本轮私有目录和容器，不能用于工作区。项目 21 至 27 走 GPT-4.1 协议并在回环模拟文本响应。向量与重排走独立网关的 2、3 号测试项目。专用模型只读本机文件，禁止远程代码。模拟用量不进入实际扣费表。

常驻环境根据回环端口、服务制品和本轮隔离凭据生成私有 Compose 清单。清单在 .local/business-stack/compose.json。使用 test-business-stack up、status 和 down 管理，避免手动复用旧端口或旧凭据。Redis、测试订单与任务状态仍是临时数据。.local/business-data 保存通过整套验证的合成知识清单、前一版本和有界模型缓存。重启后首次 verify 按清单恢复向量索引并重新验权。服务二进制、挂载脚本或模型更新后使用 down 和 up 重新创建，随后执行 verify。

知识服务在显式文档范围内融合向量和二值词频 BM25，再按版本和权限过滤。开启 RAG_QUERY_ADAPTIVE 后，weighted_max 高分差问题省去重排，前两条接近且第三条落后时只重排头两条。硬重排阈值优先。模型缓存以权重、实现、分词器以及完整请求的摘要为键，最多 2048 条，只用于当前断网合成租户。缓存不复用身份、授权决定和最终知识检索结果。P95 覆盖 48 次知识服务查询，上传、独立模型对照、聊天和授权负例单独执行。查看 work.embeddingHits、work.rerankHits 和 work.rerankPairs 可区分缓存与实际计算。

tests/business/catalog.json 以文档名称和内容寻址，问题变更触发复测，未变文档复用编号。原子切换清单限定可见文档。rebuild 重新生成候选，rollback 复测并回到前一清单，阻止相同失败版本自动重上。drill 临时替换最后一篇的名称，核对其他编号、重跑检索、回退并恢复原始指针。任何应用回归失败均恢复入口，磁盘只接受已验证的快照。原始文档只在隔离容器内留存到重建。

### 定时评测与发布

~~~sh
scripts/business-watch run
scripts/business-watch install
# 其他明确绑定的本机项目可独立执行
scripts/business-watch run --project 11
~~~

本机原生工作区为预算归属时才写入评测历史。macOS 用户级任务每 15 分钟检查常驻栈，每 24 小时、清单变化或上次失败时运行完整评测。连续健康失败或达到 28 天时回收并重建自有容器。仅从本机目录运行受信代码。核对 12 类 48 问的初排、独立交叉编码器和实际知识服务，另查文档授权、工作流审批、会话隔离、订单工具、SQL 只读拦截、评测输入和七组应用配置。保留召回率、MRR、P95、编码量、双跑对照和脱敏用量。退化时将 HOLD、原因与保留稳定版本建议写入数据库，告警写入 .local/business-watch.log。待交付结果保存在 .local/business-watch.json，先查原号再重试。停止时先运行 scripts/business-watch uninstall，再运行 scripts/test-business-stack down。down 仅在容器归属全部匹配时删除断网环境和测试数据。

评测历史通过 GET /admin/v1/projects/{p}/business-reviews 提供给有发布权限的账号。服务端使用最近的隔离回归作否决条件，26 小时有效。它不能代替正式双跑。获得费用及授权后，在受信评测机上用 8.2 的真实客服报告与 8.6 的两侧追踪读取凭据执行下列命令。部署编号取自目标项目，基线使用该项目当前稳定路由，候选可以来自独立验证项目。

~~~sh
python3 -B scripts/business_history.py "$PROJECT" "$DEPLOYMENT" report.json manifest.json retrieval --control "$CONTROL"
~~~

正式任务直接采集业务追踪和网关用量，核验五项客服事实、引用和三档检索，再在同一事务写入脱敏报告及一次性回执。服务端在项目行锁下重新检查稳定版本、目标部署、最近正式结论、24 小时凭据、样本对应、原始用量、首帧与整体 P95、评分和总费用。缺证据返回 HTTP 412，发布版本不递增。首版模拟路由切换到首个完整配置和灰度撤回稳定版保留原有通道。现行故障自动回退不受阻断。禁止用本机文件、人工修改决策或模拟数据放行。项目未绑定、费用未确认、外部容量未验收时不可宣称已上线。

### 已撤销记录补齐

scripts/reconcile-revoked 只处理本机策略 833 至 854 的特定缺口。默认在事务中验证并回滚。对应授权下加 --apply 会备份并检查两库，在预算互斥、业务空闲和表锁下追加七条已撤销档案、二十一条审计及一笔失败调用关联记录，逐条推进策略。已有账本或路由不符时回滚。已一致时不写入。账单缺口须按原流程核对供应商账单，HTTP 429 不作为零费用凭据。

## 10. 联动运行与证据范围

| 合成检查 | 数量 | 核验内容 |
| --- | ---: | --- |
| 两跳检索 | 4000 | 100 道独立问法、4 种进线背景和 10 组范围或身份组合，检查入口、目标、正文、分类与跨租户拒绝 |
| 客服检索 | 150 | 10 个主题、三种问法、五种进线背景，检查前三条来源 |
| 知识库 | 200 | 全库、指定、空集、排除、双问题分别检索 |
| 多轮 | 100 | Java 和 Python 各 50 组隔离会话，检查历史回传 |
| Agent | 150 | 15 个合成用户核对九笔订单和一个其他租户订单 |
| SQL | 150 | 75 档金额的实际统计与删除、改写、新增拒绝 |
| 工作流 | 100 | 25 个用户与四种 scope 组合 |
| 安全 | 100 | 租户 B 读取隔离订单号时不可见 |
| 认证故障 | 100 | 五个入口、五个身份及缺失、签名、受众、过期四种错误 |

这些参数化检查验证服务契约，不能用于估算真实模型准确率。另保留 48 个查询的三路对照、14 个端到端检查和七组绑定。控制台的模型页展开评测历史可查看模拟费用、各应用 P95、每任务均价和每个应用最慢任务的调用时间线。只存相对毫秒、应用、模型别名、用量和费用，最多展示 32 次调用。计时从应用发请求开始，条长取对应网关回执。任务均价按租户、部门、用户和任务联合分组。价格是测试约定，禁止与供应商实付合并。

V54 保留正式双跑和隔离回归门禁，逐笔要求 decision_log 中项目、型号、成功状态和当前完全生效的提示词版本相符。无模板的项目使用 0。切换模板、模板灰度期间、旧路由基线及不完整的九组检查均不能沿用旧证据。真实双跑 manifest 的 oracle 和 candidate 都需由评测机随运行记录 knowledgeDigest、contract、artifactDigest，分别对应合成清单、评测实现与被测栈制品。两侧必须相等并与最新隔离回归的 suite.version、suite.contract、suite.artifactDigest 相符。缺失即 HOLD。摘要依赖受信评测机，真实网关回执另由数据库核验。回退时保留 V54 和已有记录，重新评测稳定版本，不手工改写回执。

项目 1 的定时任务在每次巡检完成后核对本机两库的策略、水位、完整账本摘要。仅当原生持有预算、两库一致且备用端没有正式业务评测时，才按原编号和时间幂等追加本轮隔离报告。已有记录只比较内容。差异记录在 .local/business-replica.json，巡检失败时查阅 business-watch.log。凭据、账务、正式评测与预算归属均不自动修复。停止任务执行 scripts/business-watch uninstall。

自动路由中，带工具请求和退款审批、取消订单、冲突条款等动作优先选择强模型。维持固定路由、质量覆盖、定价、已批准双版本、灰度桶及观察模式限制。隔离文本服务继续固定 GPT-4.1 协议，真实切换需要项目开启自动路由并提交合格证据。

### 10.1 运行和恢复

- 单次完整回归共 5050 项参数化检查。其中两跳测试使用合成文档显式标记目标，验证范围与两跳证据，不代表模型能自主分解 4000 个问题。隔离环境给第二个合成租户单独绑定向量项目 12。应用可见目录不含测试入口。目录切换不删除历史文档。
- 启动期间每两项应用等待一次就绪。状态检查覆盖 8 个 HTTP 健康端点和 7 个依赖端口。定时任务发现服务连续不可用会先尝试恢复退出的无状态应用。恢复范围只含已核对 Docker Desktop 上本轮标签和容器 ID 的订单、评测、分析、AgentScope 和原 Java Agent。依赖或知识服务退出时沿用整个断网栈重建路径。重建会清空合成会话，持久清单保留。
- `scripts/test-business-stack failover` 在隔离栈停止分析服务并复用退出实例，计量从停止到全部探测恢复的时间。该命令不改变真实路由，单实例重启期间存在中断。`recover` 仅尝试恢复已有退出实例。用 `drill` 验证索引增量与回退。所有操作与定时评测共用栈锁。
- `scripts/nexus doctor --deep --json` 对稳定差异返回两端数量与原生减 Docker 的差值。行数相同但摘要不同时标为 content，账务来源另给最后 UTC 日。写入期间变动的来源不自动修复。独立 PostgreSQL 测试通过 pg_dump 在内存中保留合成库逻辑备份，再用 pg_restore 恢复到新实例并核对路由、正式回执、错题、账本指纹和放行判断。用时包括新实例初始化，不能外推到正式数据量。
- 隔离授权观察在进入首轮前失败时生成 monitor-preflight.json，首轮后失败保留在 monitor.jsonl。用 `scripts/nexus observation --json` 核对状态。耗时使用微秒，GC、连接获取、CPU 和失败次数是相邻快照增量，线程数和待连接数为瞬时读数。采不到指标时省略，预检失败不计一轮。短测不与 24 小时观察拼接。

### 10.2 版本冻结与回执

受信任的本机评测机准备 targets.json，根节点含 oracle 与 candidate。每侧只需要正整数 project 和经过确认的非空 allowedSources 字符串数组。命令只读取本机配置、输出新文件，不调用推理。

~~~sh
python3 -B scripts/business_manifest.py targets.json frozen.json
# 已授权的真实双跑完成后，再读取报告编号并复核所有版本
python3 -B scripts/business_manifest.py frozen.json manifest.json --report report.json
~~~

两次读取的项目、授权来源、路由版本、GPT 型号、部署、全量模板版本、知识摘要、评测实现及制品必须相同。制品摘要覆盖常驻栈七个 JAR、网关可执行文件和 Python 源码。仅适用于运行这些制品的评测环境，不能证明远程实例与本机相同。真实报告沿用第九节逐笔核销流程。任何一次放量前重查数据库。模拟回放只有否决权。

### 10.3 操作入口

- 模型页的评测历史展示应用分布、匿名租户、部门、用户和步骤的分组数量、合计与最大值。时间线有对应回执时显示排队和首包。它只覆盖应用发起到网关计时，未采集的数据库和工具内部耗时留空。费用为固定测试价格乘以用量。定时任务仅对同版题库的前一成功基线比较成本，单任务均价增加超过 20% 时拦截，不改写原基线。
- 研发项目 1 的管理员在基准评测页展开已完成的终评，选择评分 0 或 1 的公开题，归因为检索、推理、工具或格式，填写 JSON 参考答案。保存与审计同一事务，重复来源和已有题返回冲突。进入下一次人工发起的公开题快照，保存不触发模型。已有题库的 40 题上限仍然适用。
- 提示词版本页支持将变量草稿展开到发布表单。变量留在浏览器，只替换一轮。核对正文后再走已有灰度和版本对照。开发者入口提供 Python、Node.js 和 Java 21 服务端示例，密钥只从环境读取。

### 10.4 冷热缓存复测

`scripts/test-business-stack latency` 使用栈独占锁和当前已发布清单。临时将断网模型容器内的合成分数表换成空表，两遍顺序相同的请求结束后恢复原表。脚本在同一进程存活期间用 finally 恢复。若进程被强制终止，检测到残留 saved_ 表会停止下一轮测试，需先离线核查。不要在业务数据库运行。冷缓存指向量和重排结果未缓存，两个模型均已加载。热缓存要求所有向量和重排请求均命中。两次排名、清单与授权范围必须相同。targetMet 仅在两轮 P95 分别不超过 300 和 50 毫秒时成立。这是性能观测，不进入正式放量凭据。

连续复测用 `scripts/test-business-stack latency --rounds 3`，可选 1 至 10 轮。多轮输出 rounds 数组，每轮重新换表，全部达标才返回总体 targetMet 为真。逐题核对完整文档顺序、类别和重排调用次数，跨轮核对包含索引快照的 rankingDigest。重排降级、混入其他模型请求或排名变化会终止本次测量。slowest 为最慢三道题的序号和计时，向量及重排耗时包括分数表访问。每题的计数读取在查询计时区间之外。maxMs 用于查看 48 题的 P95 未覆盖的两次最慢请求。内核提供调度计数时，modelThread 记录一对冷热查询期间模型主线程的 CPU 时间与可运行排队时间。该值不包括其他线程，也不能代表整条链路的排队耗时。

隔离栈镜像需提供 GNU timeout。容器内分别限制冷热对照 240 秒、索引验证 420 秒、主链路 180 秒、扩展评测 600 秒。到期即终止，进程两秒内不退出再强制回收。外层 Docker 客户端额外等待五秒供退出和回收，超时轮仍失败。若客户端或 Docker 服务异常中断，先核对有无在途进程，不能只凭宿主机进程退出推断容器内评测已结束。

定时合成套件另外验证 4 个分组和 1 个实验部门的模拟文本费用合计等于全量回执。部门来自签名身份的 dept 声明。线上旧令牌可能没有此字段，统计中仍以未归属处理。

### 10.5 并发巡检与模拟预算

常驻断网栈使用独立 Redis 和每日 500000 模拟 Token 的租户上限。此前累计 80080 时，Agent 下一次预留已经超过默认 100000 的剩余额度。保留计量和上限，避免同日多轮验收共用生产默认值。此配置只由常驻栈启动器传给断网 Java 容器。用 `scripts/test-business-stack budget` 验证独立测试租户的整额预留、零消耗结算、重复结算，以及结算前后超额请求均被拒绝。

评测调度锁和栈命令锁分别防止重复调度和并发修改。栈命令争锁返回 75。定时检查顺延，手动检查返回 75，二者都保留上一份报告。只读就绪探测可重试两次，持续失联仍按失败处理。查看 `.local/business-watch.json` 的 reason 和 run 识别最近报告。若未恢复，先查 `scripts/test-business-stack status`，再单独运行 `scripts/test-business-stack verify` 定位失败步骤。避免并发执行评测和索引演练。回收中断时可重试 down。先确认缺失的完整容器编号已不存在，再回收仍带本栈标签的实例。标签异常或额外实例都会中止回收。

### 10.6 联合发布工作台应用

`scripts/business_publish.py` 只连接本机原生预算工作区和指定的回环工作台，使用已有 V54 审批和 Java 工作台的版本检查。仅支持完成真实双跑后直接切到稳定版的 OpenAI GPT 路由。工作台使用运行时目录内的逻辑别名。发布前后由工作台按当前可信租户，使用推理实例已经加载的项目映射核对项目编号和实际固定型号。仍在灰度、只有别名而未固定 GPT 型号、项目不符、有备用模型或缺少新鲜回执时停止。此命令不切模型、不创建密钥，也不代替既有发布授权。

先在工作台保存应用草稿，用工作台的短期内部访问凭证设置 WORKSPACE_TOKEN，并在 WORKSPACE_PORT 指定本机 conversation-service 端口。计划文件只含标识、版本与摘要。核对应用、目标范围和项目归属后再执行写入。

```bash
python3 -B scripts/business_publish.py plan "$PROJECT" "$APP_UUID" TEAM .local/publish-plan.json
python3 -B scripts/business_publish.py apply .local/publish-plan.json
```

控制器先读取原生 PostgreSQL 当前稳定部署、关联 LIVE 评测、知识与制品摘要，重查 business_ready。工作台按当前凭证核对应用、Agent、路由和可选知识库。写前再次校验计划，服务端只接受本人最新草稿与当前依赖精确匹配的版本。请求丢响应后只读取历史。同一草稿重复提交受期望版本和数据库唯一键限制。两套系统之间没有分布式事务。写后出现路由变化时，保留历史并阻止继续自动操作。按工作台历史核对应用版本，需要恢复时将旧配置保存为新草稿，重新校验发布。原有工作台独立发布路径仍可使用，联合门禁只约束上述控制器。

### 10.7 断网联动验证

常驻测试栈在独立 MySQL 临时卷内运行 conversation 和 knowledge-ingestion 的正式迁移，使用单独应用账号。仅合成栈开启个人重试与 AgentScope 优化模式。运行 `scripts/test-business-stack verify` 后可执行以下两个命令。

- `scripts/test-business-stack branches` 选取一条正常不重排的合成问法。本人负反馈后触发全量召回，另一用户保持原策略，本人改为有帮助后恢复。查询只在原授权文档范围内运行。随后实际调用 AgentScope 的 DAG 接口，检查订单命中、缺失时仅对应节点执行，每次只有来源节点发出一次工具调用。评审阶段通过隔离 Agent 项目显式绑定 chat-judge，模拟模型按订单回执和已执行分支返回汇总与结构化评审，不能用于评判真实模型质量。
- `scripts/test-business-stack publication` 使用合成批准信号与真实隔离工作台验证同型号跨项目拒绝、资源漂移和写后丢响应。真实 V54 数据库门禁单独由 tests/business_release.py 使用临时 PostgreSQL 校验。两者都不能生成真实发布资格。

订单服务的 Server-Timing 使用 order-store 指标，覆盖按租户执行的订单读取与结果映射。AgentScope 通过 OpenTelemetry 记录工具调用，已配置回执目录时另外写入匿名 .span。业务评测按租户、部门、用户和任务核对 151 笔订单调用。控制台的应用时间线显示工具总时长和其中的订单读取时长，二者不重复计费。其他类型的工具仅有 HTTP 追踪，尚无全部 Mapper 的单条 SQL 耗时。回滚时先停用新评测任务，再回退执行器，保留数据库和既有回执。

## 检索证据、文档定位与性能复查

知识服务处理版本 `knowledge-structured-v8` 的[文档支持矩阵](https://github.com/lirji/langchain4j-platform/blob/d03f4e9/docs/对话与检索/知识库文档支持范围.md)区分了结构化定位、正文提取和待验证场景。新处理版本只影响新准备的文档。旧版本索引先离线重建和核验，不覆盖现行快照。

切片调整前先核对[两轮调查和未决问题](CHUNKING_AUDIT.md)，再按 [Chunking 重构方案](CHUNKING_REFACTOR.md)分阶段对照。[v8 离线复验](results/chunking-v8.md)已覆盖首批修复。启用 `parent-child` 入库后，主查询可传 `includeContext=true`。检查可选的 `contextText`，`text` 保留子块原文。验证规则与例外是否同时返回时，应检查回答环节实际拿到的内容。复现实验见[组件级样本](results/chunking-15a6068.md)。

[v9 技术设计](CHUNKING_V9.md)规划逐句证据、复合键、续表、代次隔离和[迁移演练](chunking-v9/MIGRATION.md)。[逐句证据归档](results/chunking-v9-evidence.md)与[表格规划](results/chunking-v9-tables.md)已完成隔离联验，新增在线协议与迁移命令尚未实现。下方对照工具按现有命中级协议验收，不能用它证明句级定位正确，也不能代替代次切换的授权和恢复证据。

### 不依赖模型的来源对照

在仓库根目录执行 `python3 -B tests/retrieval_evidence.py --stdin < cases.json`。输入为独立标注和已有脱敏命中。以下样例的文档命中排名是 1，正确证据排名是 2，evidenceMRR 得 0.5。

```json
[{
  "allowed":["policy"],
  "gold":{"docId":"policy","version":"2","location":{"source_page":"2","source_table":"1"},"row":4,"exact":"退款期7天"},
  "hits":[
    {"docId":"policy","version":"2","text":"旧规退款期30天","sourceMetadata":{"source_page":"1"}},
    {"docId":"policy","version":"2","text":"退款期7天","sourceMetadata":{"source_page":"2","source_table":"1","source_row_start":"3","source_row_end":"5"}}
  ]
}]
```

- `allowed` 来自该次查询的可信授权清单。越界或公共命中会使此私有语料评测失败。评测器不负责执行线上授权。
- 位置字段使用字符串，row 是从 1 开始的逻辑行号。没有对应位置的命中不计正确。exact 比较完整片段，contains 只检查子串，涉及金额、否定词和期限时优先标注完整原文。
- 先用同文档不同页的冲突条款、不同版本和表格错行做反例。输出只含汇总，真实原文与授权清单不要提交到仓库。

### 需要隔离业务栈的复查

`scripts/test-business-stack latency --rounds 3 --check-slo` 在既有专用合成环境内执行。测量过程临时切换模型缓存表，禁止指向业务数据库。冷热排序摘要包含文档、版本、分块、来源位置和原文摘要。现有短文清单按整段原文核查，长文按独立标注另测。任何一轮冷 P95 超过 300 ms 或热 P95 超过 50 ms，命令输出报告后返回失败。

先看 rag.query.stage 中的召回、融合、版本、授权和重排，再比较 rag.retrieval.queue、rag.retrieval.source、rag.vector.embed 与 rag.vector.search。并行耗时不能相加。工作节点解析、分块、增强和向量生成由 rag.ingestion.stage 按阶段区分。

巡检提交后断连时，先按原编号向主库查单。已提交的结果沿用原完成时间。未提交的成功结果转为 HOLD，标记 UNCOMMITTED_REVIEW，下一轮重新评测。历史状态缺少完成时间时不延长有效期。清单在评测中发生变化时标记 CATALOG_CHANGED。
