# V1 接口与数据契约草案

[English](CONTRACTS_EN.md) · [中文首页](../README_CN.md) · [文档索引](README.md)

> 当前研发工作区使用 [OpenAI 真实模式](OPENAI.md)。下文涉及 mock、模拟副本和两次调用限制的步骤仅适用于独立测试环境或旧版冒烟。真实工作区使用 scripts/verify --live。

> V1 之后的运行方式见[多副本与集群指南](FLEET.md)，测试结果以[最新逐项验收](FLEET_RESULTS.md)为准。

## 当前可调用入口

以下是单机版实际契约。管理请求使用本地 HTTP Basic，写请求额外携带 X-Nexus 值 console。路径中的 p 表示项目编号。项目标识用于缩小范围，最终以登录身份授权为准。内部接口经 X-Service 验服务身份，外部推理使用项目 Bearer Key。错误码表和远期数据模型保留为演进设计。

| 方法与路径 | 实际行为 |
|---|---|
| GET /admin/v1/projects/{p}?page=0 | 工作区、可见项目、模型、历史、当前策略、用量汇总和每页 20 条明细 |
| POST /admin/v1/projects/{p}/keys | label、hours，1–720 小时。返回 id、secret、version，仅展示一次 |
| POST /admin/v1/projects/{p}/keys/{id}/revoke | 空对象，重复撤销无副作用 |
| POST /admin/v1/projects/{p}/models | provider、model，创建不可变的部署绑定，当前以绑定 ID 作为版本标识 |
| POST /admin/v1/projects/{p}/revisions | deployment、expected、idem、可选 percent。详见[灰度契约](ROLLOUTS.md)。冲突 409，成功返回 revision、deployment |
| GET /internal/v1/snapshots/current | version、until、routes、keys，全量拉取 |
| POST /internal/v1/snapshots/acks?version=1 | 版本回执和心跳 |
| POST /internal/v1/usage | 事件字段见 gateway/state.go。统一由请求编号去重，同键异参 409 |
| GET /v1/models | 列出可用别名 |
| POST /v1/chat/completions | 详见[OpenAPI](openapi.yaml)。上限 64 KiB，默认 128 个输出 Token，手动云端模式需显式设置最多 32 |

### 目标契约草案（尚未全部实现）

管理 API 前缀 `/admin/v1`，平台内网 API 前缀 `/internal/v1`，外部推理仅开放 `/v1` 下声明的路由。管理身份、服务身份、推理 Key 分开验证。平台从可信身份确定授权项目，拒绝用请求头覆盖租户。

| 方法和路径 | 输入与行为 | 成功结果 |
|---|---|---|
| POST /admin/v1/projects/{id}/keys | scopes、expires_at，管理员创建平台 Key | 201，仅创建时返回一次秘密，存验证摘要和 Key ID |
| POST /admin/v1/keys/{id}/revoke | 校验所属项目，撤销并递增策略版本 | 200，返回版本与传播状态 |
| POST /admin/v1/models | project_id、name、version、provider、remote_model、credential_ref | 201，生成不可变模型版本，凭证引用来自允许列表 |
| POST /admin/v1/deployments | model_version_id、channel_id，检查受信渠道 | 202，返回操作 ID，托管模式只登记逻辑绑定 |
| GET /admin/v1/deployments/{id} | 仅所属项目 | 200，返回目标版本、实际状态和原因码 |
| POST /admin/v1/endpoints/{id}/revisions | deployment_id、expected_revision、Idempotency-Key | 202，保存候选发布，旧版本仍可查询 |
| GET /internal/v1/snapshots/current | gateway_id 从服务身份取得，携带已知版本 | 200，完整版本或可信续期，含过期时间 |
| POST /internal/v1/snapshots/acks | revision、gateway_id、applied_at | 200，匹配身份且只推进已应用版本 |
| POST /internal/v1/usage | request_id、event_id、终态、用量与来源 | 200，重复同内容返回原结果，冲突 409 |
| GET /admin/v1/usage | project_id、起止时间与有界分页 | 200，已确认与未知分别汇总 |
| GET /v1/models | 平台 Bearer Key | 200，只返回可调用别名 |
| POST /v1/chat/completions | 平台 Bearer Key，请求示例如下 | 200，JSON 或 text/event-stream，返回 X-Request-Id |

```json
{
  "model": "nexus-chat",
  "messages": [{"role": "user", "content": "请只回复 OK"}],
  "max_tokens": 32,
  "stream": true
}
```

普通响应包含 id、model、choices[].message.content、finish_reason 和可用的 usage。流式按 SSE 事件边界解析，支持跨 TCP 分片的 UTF-8、空增量、仅 usage 的帧与结束标志。输出使用别名，正常结束恰好一次 `data: [DONE]`。缺少结束帧记为异常，不能补成功。客户端未要求 usage 时仅内部采集。网关生成 request_id，单次客户端重发产生新请求，首版无推理结果去重承诺。

响应提交前错误统一为下列形态，附请求标识。提交后中断只关闭流、记录原因，禁止拼接另一次生成。

```json
{"error":{"message":"请求超过并发限制","type":"rate_limit_error","code":"gateway_concurrency_limit"}}
```

| HTTP | 稳定 code 示例 | 行为 |
|---|---|---|
| 400 / 413 | invalid_request / payload_too_large | 入站校验失败，上游零调用 |
| 401 / 403 / 404 | invalid_key / scope_denied / model_not_found | 未授权模型与不存在模型同样返回 404 |
| 409 | revision_conflict | 重新读取，禁止无条件覆盖 |
| 429 | gateway_concurrency_limit / upstream_rate_limited | 区分本地和供应商限额，按实情返回 Retry-After |
| 502 / 503 / 504 | upstream_error / policy_unavailable / upstream_timeout | 脱敏，推理不透明重试，未明确结果保留未知状态 |

## 最小关系模型

所有业务表有主键、UTC 时间、表与列注释。跨项目关联采用项目范围的复合唯一键和外键。域内写入由对应模块持有。软删除、分页排序与在线索引在首版迁移中具体化。

| 域 | 表与最小字段 | 必须保持的约束 |
|---|---|---|
| iam | tenant、project(tenant_id)、project_member(project_id,user_id,role)、api_key(project_id,key_id,digest,status,expires_at) | key_id 唯一，项目成员唯一，停用后不可重新签入 |
| model | model(project_id,name)、model_version(model_id,version,provider,remote_model,credential_ref) | 项目内名称唯一，同模型版本唯一，变更新建版本 |
| serving | deployment(project_id,model_version_id,channel_id,state,generation)、endpoint(project_id,alias,current_revision)、route_revision(endpoint_id,revision,deployment_id) | 项目内别名唯一，版本只增，禁止跨项目绑定 |
| governance | operation(project_id,action,idem_key,fingerprint,result_ref)、audit_event、snapshot_ack | 幂等键按项目和操作唯一，同键异参拒绝，审计与变更同事务 |
| metering | usage_record(request_id,project_id,key_id,revision,provider,remote_model,outcome,usage_state,input_tokens,output_tokens,provider_request_id) | request_id 唯一，Token 非负可空，按项目和时间索引，补录需留痕 |

V2 增加 replica、traffic_policy、resource_quota、quota_reservation、benchmark_task 和 benchmark_result。V3 引入 cluster、node、gpu_device、resource_pool、model_artifact。实际结算另建 price_rule 和 billing_record，固定币种、价格版本和精度。

## 三条一致性规则

**发布与撤销。** 管理写操作使用幂等键和请求指纹，路由更新按 expected_revision 条件写并核对影响行数。同一事务提交审计和策略全局递增版本。网关只加载校验通过的完整快照，禁止旧版本覆盖新版本。正常拉取间隔初值 2 秒，有效期初值 15 秒，均为待测参数。过期或无可信快照拒绝新请求，进程重启不能重置旧快照有效期。已开始的流允许在总时限内结束，紧急事件摘除出口并主动断流。回滚创建更高版本指回旧绑定，保留最新撤销名单。

**部署生命周期。** 托管渠道 PENDING → VALIDATING → READY，验证失败进入 FAILED。READY 可进入 DEGRADED 或 DRAINING，排空后 STOPPED。恢复须重验，按 generation 条件更新。真实渠道验证需显式触发，保存配置不自动付费试调。自托管扩展 SCHEDULING、DOWNLOADING、LOADING、WARMING_UP、TERMINATING。路由只选 READY，最后一个副本不可用时明确拒绝。

**推理与用量。** 通过准入后，网关在持久卷顺序日志写入并刷盘 STARTED，失败则释放名额且禁止出站。上游结果按 SUCCEEDED、CANCELLED、FAILED、UNKNOWN 记录，独立标记用量 CONFIRMED 或 UNKNOWN。终态落盘后按 request_id 重放，平台事务提交后才确认，确认后才能压缩日志。进程重启发现孤立 STARTED 时只报 UNKNOWN，禁止重发推理。平台以内部服务身份和历史绑定校验归属。同键异内容隔离，未知转确认通过独立审计补录。日志禁止保存正文、令牌或密钥。磁盘满拒绝新请求，卷损坏需人工核账，首版不作财务级保证。

## OpenAI 缓存与费用估算

网关解析 [Chat Completions 用量](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)的 `usage.prompt_tokens_details.cached_tokens`，通过内部事件的可选整数 `cached` 上报。缓存是输入的子集，不额外计入 TPM。缺失或异常的上游明细保留为空。直接提交非法缓存量返回 400，同一事件重放时修改缓存量返回 409。

工作区的 usage 明细新增 cached_tokens 和 estimated_usd。totals 中 openai_requests 是本项目 OpenAI 的全部记录数，priced_requests 是能估价的条数，priced_input、cached_tokens 和 estimated_usd 只累计能估价的记录。缓存比例按累计缓存量除以累计输入量计算。没有可估价记录或分母为零时对应值展示为横线。

估算采用 [GPT-4.1 mini 标准文本价](https://developers.openai.com/api/docs/models/gpt-4.1-mini)快照 v1。每百万 Token 的未缓存输入、缓存输入、输出分别为 0.40、0.10、1.60 美元。PostgreSQL 按数字类型计算至美元小数点后七位。视图根据每条记录关联的发布版本识别模型，切换当前渠道不会改写历史。新增 GPT-4.1 价格和双模型规则见[灰度说明](ROLLOUTS.md)。估价仅适用于普通文本请求，不含特殊服务层、合同折扣及税费。价格变化时应引入按时间生效的独立版本，不能直接重算旧记录。

## 网关治理扩展

预算、预留、策略、响应头、查询筛选与时钟定义见[网关治理指南](GOVERNANCE.md)。原有接口保留，不提供任意上游 URL、自动跨供应商重试或修改历史账单的入口。

## 运营分析与追踪

[操作与接口说明](OPERATIONS.md)包含服务目标、全局告警、数据集与评分、按模型核对费用、Jaeger 查询和回归命令。追踪 UI 监听本机 19115，OTLP HTTP 接收端监听本机 19116。

## 可选推理策略与批次

聊天接口新增 X-Nexus-Route 和 X-Nexus-Cache 请求头。默认继续按密钥分桶并直连模型。灰度快照的 priceJSON 与 baseJSON 是候选和基线的每 Token 纳美元价格，旧控制面未提供价格时禁用双档 OpenAI 选择和缓存金额估算。严格模式下命中使用内部 POST /internal/v1/cache-hit，携带服务令牌与 id、project、generation，在项目锁内插入已关闭的零消耗记录。

主网关提供 /v1/batches 的提交和按编号查询、取消。请求格式和状态见[接口定义](openapi.yaml)，隔离、恢复、保留与计价规则见[推理指南](INFERENCE.md)。批次仅保存推理密钥编号，输入与结果在独立加密库中保留，不进入用量日志。

## 批次历史与尝试编号

GET /v1/batches 返回当前项目和密钥可读取的批次摘要，最多 16 条。按 created 倒序、id 升序排列。finished 包括所有终态，unknown 是其中无法确定执行结果的数量。列表和详情都设置 Cache-Control 为 no-store。历史只在本机保留期内可用，跨密钥查列表返回各自数据，查询他人的具体批次返回 404。

工作器在领取事务内为每次尝试生成新的 request_id。发生进程中断时保留该编号，重启不会重新执行 running 项。已写出站日志的记录可与请求查询关联。仅领取但尚未写出站日志的尝试、缓存命中、准入拒绝都可能没有供应商用量。没有用量记录不能作为安全重发的依据。
