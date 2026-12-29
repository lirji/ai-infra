# 单机开发与恢复手册

[English](RUNBOOK_EN.md) · [中文首页](../README_CN.md) · [文档索引](README.md) · [OpenAI 真实模式](OPENAI.md) · [集群实验](FLEET.md)

以下启动步骤适用于没有其他 NexusAI 实例、同名数据卷或 `.local/openai-profile` 标记的独立测试环境。普通 `up` 和 `restart` 会选择 OpenAI，已有真实模式标记时测试启动会在初始化前拒绝。用 `scripts/nexus mode --json` 预览 up 的模式，不会启动服务。校准、真实评测和 `scripts/verify --live` 可能产生费用，详见[进阶操作](ADVANCED.md)。

## 双工作区只读诊断

已有本机原生与 Docker 双工作区时，在仓库根目录运行 `scripts/nexus doctor`，自动化使用 `scripts/nexus doctor --json`。全部必检项正常返回 0，任一失败返回 1。单工作区缺少另一侧时会报告缺项。此命令不会创建工作区、启动服务、解封 Vault、切换预算或调用模型。

1. 先看两侧 `ready` 和 `pulse`。心跳只读项目 2。开启本机统一登录时先比对本机标记、Casdoor 签发方和客户端，再使用已有应急 admin。其他模式使用 team。只向固定回环地址发 GET，禁用代理和重定向。原生认证被拒或限流会暂停 Docker 心跳，其他检查继续。
2. 看 `targets`、`gateways`、`grafana` 和 `traces`。按本机启用的事件、观测、备份组件核对采集目标。每个网关的在线状态、策略、预算及工作节点须来自最近 20 秒内同一次采集。追踪检查服务注册和原生接收端连通性，核实新数据请另查 Jaeger 的最近链路。启用 Vault 时只查密封状态。恢复监控后先等两个采集周期再复查。
3. 看 `billing`。归属文件、双方心跳及四个网关读数须一致且仅一侧启用。缺证据或冲突时先查采集与策略，保留现有归属。
4. 原生常驻服务的标准输出和错误均写入空设备。停机只清理该服务旧版遗留的本机日志，遇到链接、非独占或其他用户的文件会拒绝移除。`large_log_bytes` 保留对旧版 256 MiB 及以上日志的提示。此策略不清理业务账本、账号审计或测试报告。

5. `billing_alerts` 只读取原生预算所有者的完整费用快照。按已结束的 UTC 日汇总异常、缺账单、差额和待核请求。缺账单和待核可重叠。超过 180 秒的快照显示过期，无法复核时不报正常。费用提醒和服务就绪独立，未配置供应商同步也能看到待办。项目内明细和提醒在「费用对账」查看。

本机 Compose 服务统一使用 `logging.driver: none`。修改驱动需要重建容器，单纯重启无效。保留数据卷，先核对在途任务、Vault 恢复条件与镜像。原生 Grafana 使用独立 boards 卷，旧实例迁移前应先停 Grafana，将旧容器的 /var/lib/grafana 数据迁入该卷。禁止删除数据库、审计、追踪和备份卷。

原生监控使用 `unless-stopped`，保留手动停机选择。查看追踪或诊断时避免分享含认证信息的内容。

## 启动与登录

在根目录执行。需要 JDK 21、Maven、Go 1.27.5（竞态测试需 C 工具链）、Python 3.10+、Node 24、npm、Docker Compose、Bash、curl 和 OpenSSL。构建会安装锁定的前端依赖，首次运行需要仓库网络。浏览器回归使用已安装的 Chrome。

```sh
scripts/nexus build
NEXUS_TEST_STACK=1 scripts/nexus up
scripts/nexus status
```

访问 [控制台](http://127.0.0.1:19104/)。启动脚本首次生成只限本机账户读取的 `.local/env`，admin 使用 ADMIN_PASSWORD，team 使用 TEAM_PASSWORD。macOS 可用下列命令直接复制管理员密码，登录后清空剪贴板。

```sh
awk -F= '$1=="ADMIN_PASSWORD"{printf "%s",$2}' .local/env | pbcopy
```

admin 可以访问两个工作区，team 只能访问验证工作区。创建项目密钥后立即保存，等网关显示已同步，在同一项目的在线调试中输入密钥发起请求。模拟渠道支持 !slow、!eof、!unknown、!429 和 !timeout。请求明细中的时间为北京时间，未知用量显示为横线。消息、密钥和供应商响应正文均不写入用量表。可选批处理会将输入与结果另存于本机加密库，服务令牌轮换须提前处理保留数据，见[批任务运行说明](INFERENCE.md)。

## 实际拓扑

| 本机地址 | 服务 | 启动方式 |
|---|---|---|
| 19104 | 控制台及同源代理 | Vite preview 读取 dist，仅本地使用 |
| 19100 | 管理入口 | Spring Cloud Gateway，/admin/v1 |
| 19101 | 管理服务和内部同步 | Spring MVC，/internal/v1 另验服务令牌 |
| 19102 | Go 推理网关 | /v1、/metrics |
| 19103、19107、19108 | Python 模拟引擎 | GET / 查看计数 |
| 19109、19120 | 第二网关与双网关入口 | 仅 OpenAI 真实模式 |
| 19433 | pgvector | Compose 的 nexusai_vector_data 卷 |
| 19432 | PostgreSQL 16，库与开发用户 nexus | Compose 的 nexusai_pg 卷 |
| 19105、19106 | 可选 Prometheus、Grafana | 独立 Compose，按需启停 |

服务都绑定环回地址。数据库与可选监控用 Compose，业务进程直接在宿主机运行。需要改容器网段时，先设置 NEXUS_SUBNET 或 METRICS_SUBNET。前端代理和后端服务固定使用表中端口。脚本不停止其他项目的端口占用者。测试环境修改代码后执行 `scripts/nexus build` 和 `NEXUS_TEST_STACK=1 scripts/nexus restart`。stop 保留本地数据和凭证，摘流后再停止，切勿删除数据库卷或遗失凭证。

## 验证与监控

```sh
scripts/nexus check
scripts/nexus recovery
scripts/nexus bench
scripts/nexus metrics
scripts/nexus metrics-stop
```

check 在验证工作区生成推理记录，在研发工作区登记 mock-ui 系列模型、发布后切回 mock-chat 并测试密钥。仅在专用测试数据上执行。recovery 会短暂停止控制面并重启推理网关，不能与其他用例并行。bench 只允许模拟渠道，将短测原始样本写入 .local/bench.json。

监控在 19105 的 targets 页面核对真实工作区五个采集目标，在 19106 使用 admin 和 GRAFANA_PASSWORD 登录，查看 /d/nexus。Docker Desktop 需能经 host.docker.internal 访问宿主服务。若采集不通，先直接查看 19100 和 19101 的 /actuator/prometheus 与 19102 的 /metrics。不要为监控把管理接口公开到外网。计数器随进程重启归零，累计用量以数据库为准。

## 真实渠道

当前联调选用 OpenAI。设置 OPENAI_API_KEY 后，在项目根目录执行 `scripts/nexus openai-probe`。该命令在独立 Go 测试进程中调用网关请求处理函数，按顺序发送普通与流式请求，固定短句，每次输出最多 32 Token。任一步失败立即停止，无自动重试。每次重新执行都会重新消耗额度。无需启动整套服务，临时请求事件在测试结束时清理，不进入控制台账单。常规构建与离线回归无需 API Key。

模拟环境不传递外部凭证。人工联调前确认项目额度、允许外发的测试内容及地域。仅在本机受控环境启用以下其中一个模式。

| 操作 | 需要预置 | 研发工作区登记 |
|---|---|---|
| `scripts/nexus manual openai` | OPENAI_API_KEY，按需使用 HTTPS_PROXY | openai / gpt-4.1-mini 或 gpt-4.1，见[模型灰度](ROLLOUTS.md) |
| `scripts/nexus manual bailian` | DASHSCOPE_API_KEY、BAILIAN_BASE_URL | bailian / qwen-plus |

切换模式会重启本项目业务进程。手动发布后，每次网关启动最多接受两次真实尝试，限 1 条 user 消息、512 字节、最多输出 32 Token。所有获授权的研发项目 Key 共用此额度。仅使用合成内容。额度按进程计数，重启会重置，不能作为长期预算控制。凭证不进浏览器。完成后先在模型发布页重新发布 mock-chat，等 ACK，再执行 `NEXUS_TEST_STACK=1 scripts/nexus restart` 清除真实进程配置。若已切到本地模式但旧绑定仍指向云渠道，先重新发布 mock-chat。自动冒烟与人工模式分开，见[供应商说明](PROVIDERS.md)。

## 常见异常

| 现象 | 处理 |
|---|---|
| 登录失败 | 核对账号与密码映射，执行 scripts/nexus doctor，检查 19100 和 19101 的 /actuator/health |
| 网关未同步 | 核对 policy 版本和网关心跳，过期 15 秒拒绝新推理。检查内部令牌与控制面，勿延长过期时间绕过 |
| 断流或 504 | 以 X-Request-Id 查用量明细和对应追踪。真实请求先核账，不能据此判定未计费。检查网络和 HTTPS_PROXY |
| 用量积压 | 查看 nexus_pending 和 .local/events。恢复控制面后自动补报。冲突文件以 .conflict 结尾，按请求号查数据库，不重发推理 |
| 回退路由 | 从历史重新发布上一绑定，观察新版本 ACK 和单条测试。密钥撤销不能随版本回退 |
| 存储错误 | 停止入口、保护卷和 .local/events。确认空间与权限，再重启恢复未知事件。不要清理未确认记录 |

开发态存在单实例、单卷、固定两种本地账号和无 TLS 等限制。不能直接用于公网或财务结算。

## 验证 OpenAI 费用

普通回归无需真实凭证。执行下列命令验证非零折扣、未知用量和数据库约束，事务最终回滚。

```sh
source scripts/env.sh
docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U nexus -d nexus <tests/cost.sql
```

端到端验证会临时改变研发项目路由，写入真实用量，消耗 OpenAI 额度。仅在研发工作区处于 mock 且无并发发布时运行。确保已完成构建，环境中已设置 OPENAI_API_KEY。以下命令最多发起两次固定短请求，每次最多输出 32 Token。Python 脚本结束时恢复本轮路由并撤销测试凭证，子 Shell 结束时重启为模拟模式。异常中断后核对模型发布和密钥状态。

```sh
source scripts/env.sh
(trap 'NEXUS_TEST_STACK=1 scripts/nexus restart' EXIT; scripts/nexus manual openai && python3 tests/openai_usage.py)
```

## 运营分析与追踪

[操作与接口说明](OPERATIONS.md)包含服务目标、全局告警、数据集与评分、按模型核对费用、Jaeger 查询和回归命令。追踪 UI 监听本机 19115，OTLP HTTP 接收端监听本机 19116。

## 补报与批次告警

- nexus_pending 只计扫描时的 .ready。nexus_usage_started 为执行日志，nexus_usage_isolated 为 .conflict 和 .invalid，nexus_usage_oldest_seconds 从文件修改时间计算。400、413、422 单独隔离，409 保留冲突副本，其他失败按文件退避 1 至 32 秒。检查文件权限、控制面指标和同一 ID 的账本，停网关后备份，修复原因且确认无冲突后才将原事件恢复为同 ID 的 .ready。只补报用量，不重发推理。
- WorkersOffline / BatchDelayed / LeaseChurn 检查工作进程、心跳和协调器存储。BatchUnknown 按请求号核对生成结果。UsageIsolation / UsageAge 检查上一步。VectorErrors 检查向量库与嵌入日限额。ReleaseFailed 需核对 reservation 与供应商账单，不自动清除未知费用。
- 付费在线向量化之前先获得聊天预留。命中向量缓存或未进入生成时释放未用预留，保留 RPM；释放失败保守占用预算。嵌入仍按单独日额度计费。请求共享 30 秒截止时间，HTTP 写入上限 35 秒。

### 巡检参照复核

首次成功评测记录 UNBASELINED。初始成功样本可触发累计退化告警，不能代替正式复核。复核指定项目的成功报告后，在原巡检主机执行 `scripts/business-watch freeze --project 1 --run <成功报告UUID> --expected-reference NONE`。换参照时把 NONE 换成当前 referenceRun。锁内检查未决报告、项目、口径和原版本，审计记录在对应的本机 business-watch JSON 中。备份时一并保留该文件。运行 `scripts/business-watch run` 后查 reasons 数组，各项同时保留比较对象、测量值、阈值和单位。出现 INCOMPARABLE 时先恢复原评测环境再复测，禁止删除历史来解除 HOLD。

### 离线核对每解决任务成本

由有权核对业务工单和逐笔账单的操作员在受限目录运行 `python3 -B scripts/task_cost.py window.json outcomes.json usage.json`，输入契约有[可执行样例](../tests/task_cost.py)。三个文件分别为任务清单及绑定、来自工单系统的事件数组、来自计量系统的费用数组。仅接受受信导出，工具本身无法鉴别伪造的原始凭据。每个数组上限 500 行，时间用 UTC 秒，金额用整数纳美元。以 tenant、app、task 确定任务，以 request 对应费用 id。先按创建时间选任务，再包含截止时间之前的跨日回执。未决、重开或未绑定只报已知金额，分母为零时每解决费用为空。多次运行应分别保存带 version 的输出，不能覆盖原报告。estimated、simulated 均不能当作实付金额。此命令不影响原来逐次推理成功核对及发布资格。

### 双端诊断的预期角色

`scripts/nexus doctor --recent --deep --json` 默认要求 native 和 docker 同时可用。可附加 `--topology <文件>` 读取运维维护的清单，例如 `{"revision":"maintenance-1","roles":{"native":"required","docker":"planned-off"}}`。topology.nodes 下的 firstCheck 是排查顺序。先核对采集，再检查就绪，最后看身份。计划停用仅解释观测缺口，双端就绪和退出码仍要求全量通过。最近一小时结果独立列在 recent_ok。

### 2026 年 12 月迭代的兼容顺序

1. 先发布带 V55 至 V57 的控制面，再更新网关、巡检与控制台。V55 只追加可空决策列，V56 在手工路由事务中记录发布关系，V57 复核新巡检的参照。旧格式报告继续接受原有门禁，历史迁移不改写。控制面回退时保留新增表和列，停止依赖新路由记录的灰度转全量操作。旧网关没有回执摘要，不能将其旧记录当作同号同值。
2. `GET /v1/capabilities` 与模型列表复用项目密钥和预期项目检查。客户端可把聊天别名对应的记录传给 `scripts/sandbox.py` 的 `chat_body(payload, capability)` 做本地校验。user 的长度按 UTF-8 字节计算，禁止截断。配置可能变化，服务端仍复查。旧实例缺探测接口时，不启用未知能力，不重发推理。
3. 模型页按需请求 `GET /admin/v1/projects/{p}/release-readiness?deployment={uuid}&expected={revision}`。只读预检针对业务证明，最终发布另行检查项目、角色、模型、幂等号和版本。新灰度转全量要有相邻两次手工发布、同基线、同目标、同一评测号和摘要。撤回、缺记录和更换目标不能沿用旧证明。
4. 新巡检首次成功只供观察。按前文复核冻结后重跑。口径变化时用 `scripts/business-watch sample --project 1` 取得新样本，这一轮会阻止准入。确认新数据集与成本口径后再用预期旧参照号执行 freeze。不要清空状态文件。原始报告保存在 business_review，复核历史保存在单机状态文件，不具备跨主机仲裁能力。
5. `NEXUS_DECISION_RECEIPTS=1` 仅用于已接入平台库、有持久事件目录的隔离网关。它在路由决策阶段保存草稿，在请求结束时持久化元数据。使用现有网关数据库连接，未提供额外的 HTTP 写入口。每个网关的事件目录下有独立 decisions 目录，单文件最大 12 KiB，最多 10000 项，每秒最多扫描投递 64 项。监测 decision_pending、decision_gaps、decision_conflicts 和 decision_errors_total。缺失终态只留草稿，异值转 conflict，不允许推定成功、手工改文件或重发模型请求。切回前先停新评测，等投递排空，保留未决和冲突文件供核对。未完成自动摘要之前的持久化、跨节点接管和集中报警验收，禁止直接用于生产评测。

### 离线 AI 与恢复验证

这些入口仅处理已授权、按用途准备、按保留期管理的输入。样例为临时合成数据。输出不授予发布资格。

| 入口 | 使用范围与停止条件 |
| --- | --- |
| [证据规则](../scripts/evidence_pilot.py)与[调用样例](../tests/evidence_pilot.py) | decide 接收受信视图、检索回调和当前视图复核回调。只在同一制度版本内核对已验证字段，最多补检一次。无权、超时、冲突或关键例外缺失均不输出答案依据。pages 只融合已有候选并复核原页，未生成页图或视觉嵌入。 |
| `python3 -B scripts/router_pilot.py dataset.json` | [输入示例](../tests/router_pilot.py)。训练、校准、留出集按题族及时间隔离。只有可路由范围才计算费用机会。真实盲测与独立复核前不使用线上样本。隔离网关可把输出文件路径设为 NEXUS_ROUTER_SHADOW_FILE，随策略刷新读取。有效期用 UTC 秒，制品上限 32 KiB，仅匹配项目、模型对和证据号时计入 router_shadow_eligible_total 与 router_shadow_economy_total。撤下文件或清除开关后刷新策略。没有新增模型请求或实际换模。 |
| `python3 -B scripts/tool_receipts.py manifest.json events.json domain.json` | [输入示例](../tests/tool_receipts.py)。三份文件分别来自受信工具清单及绑定、执行方和业务系统。不向工具发指令。UNKNOWN 只允许追查原号，禁止重新派发。缺领域回执、参数或授权修订冲突时维持 HOLD。 |
| `python3 -B scripts/v9_evaluation.py recovery plan.json observations.json` | [输入示例](../tests/recovery_watermark.py)。时间均为毫秒，清单锁定硬件、版本、恢复点、责任人和删除样本，位点按连续记录计。复算 13 类存储与源站断开、权限、删除及计量证据。只检查导出，不执行主备切换。 |
