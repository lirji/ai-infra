# 本机 Docker · OpenAI

[English](README_EN.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

这是已有 NexusAI 工作区的独立副本。全部端口仅绑定宿主机回环地址。使用原工作区的管理员登录信息。

| 服务 | 入口 |
|---|---|
| 日常主控制台 | <http://127.0.0.1:19104/> |
| Docker 运维入口 | <http://127.0.0.1:19204/?standby=1> |
| OpenAI 兼容 API | `http://127.0.0.1:19220/v1` |
| 网关就绪数 | <http://127.0.0.1:19220/ready> |
| Prometheus | <http://127.0.0.1:19205/> |
| Grafana | <http://127.0.0.1:19206/d/nexus> |
| Jaeger | <http://127.0.0.1:19215/> |

## 首次部署与更新

在仓库根目录执行。需要 Docker Compose v2、Java 21、Maven、Go、Node.js、Python 3 和本机 Chrome。沿用已有的 .local/env、.local/openai-profile 和环境变量 OPENAI_API_KEY。默认网段 10.219.95.0/28 如有冲突，在首次启动前设置 NEXUS_POD_SUBNET。

```sh
scripts/docker-openai build
# 仅首次创建空副本时执行下一行。源库需在线，复制期间暂停业务写入。
scripts/docker-openai seed
scripts/docker-openai up
scripts/docker-openai status
scripts/docker-openai verify
```

更新时跳过 seed。seed 按顺序复制主库和向量库，两个库分别恢复到独立卷，无法保证跨库同一时点一致。源库有有效调用密钥、排队或运行中评测、未完成批次，或目标库已有表时会拒绝初始化。两套环境后续的账单、配额、密钥与配置独立。仅在一套环境中开启真实流量，避免同一 OpenAI 账户的预算被重复使用。

verify 在指标采集完成后执行，检查双网关、工作节点、权限、监控和浏览器页面，不提交推理。首次启动或更新后，监控可能需要几个采集周期才有数据。实际生成、嵌入和质量评测会消耗 OpenAI 用量。

## 停止与恢复

scripts/docker-openai stop 保留数据。OpenAI 密钥经标准输入写入内存卷，up 启动本机 Python 会话进程，每 20 秒检查同一 Docker 上下文、同一容器 ID 的内存卷。卷为空时才补写。stop 注销会话。宿主机重启、会话进程退出或容器替换后，需在已加载密钥的终端重新执行 scripts/docker-openai up。更换终端凭据后执行 up 更新内存卷和监视会话。其他服务设置位于本机私有目录 .local/docker-secrets，随数据卷一起保护。不要提交本机设置或数据库快照。

该部署共享单机网络命名空间。两个网关仅提供进程级冗余。不要把端口直接对公网开放。原生实例的长测与 Docker 实例分开统计。

## 预算与切换

首次创建 .local/budget/owner 时写入 native。原生实例保留付费调用权。备用 Docker 副本仍可查阅控制台，推理返回 503 budget_owner_inactive，嵌入和启动质量评测同样受限。两套网关分别读取相同的归属文件，缺失或异常时拒绝放行。独立启动的其他工具不受这一工作区保护。

切换必须先在两套工作区停发新请求、撤销有效调用密钥、清空批次与评测、完成账单核对，确认目标余额已按真实消费调整。保留两个数据库在线，停止两套控制面、质量进程与网关，暂停自动拉起。执行 scripts/docker-openai owner docker --reconciled 后再用 scripts/docker-openai up 启动。反向切换使用 native。切换不复制或合并账本，不要直接编辑归属文件。原生版首次恢复前须构建升级后的代码。

## 运行验证

- scripts/docker-openai verify 检查两台网关预算归属、控制面策略、工作节点、采集与浏览器。备用状态仍可验证，不会提交推理。
- python3 scripts/soak.py --docker 默认每 30 秒采样一次，持续 24 小时，追加 .local/docker-soak.jsonl。独立锁防止重复启动。检查入口、指标新鲜度、双网关策略、预算归属、工作节点与队列年龄。无推理流量，不能替代压力测试。
- python3 tests/docker_key_session.py 用一次性断网容器验证空卷恢复和已有值保护。节点探针按自身最近一次成功上报计时，6 秒过期。Prometheus 规则变更后先 promtool check rules，通过后向 Prometheus 发送 HUP 重新加载。
- V25 保留 decision_project_time、usage_by_project，仅在定义相同且有效时移除重复索引。控制台概览、用量、模型、密钥页保留 4 秒明细刷新；其他页面每 4 秒检查 /pulse，版本变化时刷新，最长 60 秒更新一次完整数据。
- [Kubernetes 工作节点与弹性伸缩](../worker/README.md) 需要私有 HTTPS 调度入口。

## 后台任务连接池

结算、评测使用 PgBouncer 的事务池，主库最多 4 条连接，向量库最多 2 条，排队最多 5 秒。控制面、Flyway 与网关保留直连。19434 和指标端口 19435 仅在共享网络命名空间内可用。前端用独立 SCRAM 凭据，监控用单独的 pool_monitor。后端沿用本机 PostgreSQL 的回环信任配置，仍须把同一网络命名空间视为同一信任域，不适用于跨主机部署。

临时表必须在事务中创建并在提交时释放，不可依赖会话状态。bash tests/job_pool.sh 检查认证、并发复用、回滚及临时表。连接数上限只针对后台任务。监控见 [连接池看板](http://127.0.0.1:19206/d/nexus-job-pool)。首次启动后需要至少两次成功采集才能校验速率面板。

## 凭据轮换与滚动更新

默认使用终端的 OPENAI_API_KEY。已有 Vault Agent 时，可将 NEXUS_VAULT_AGENT_FILE 指向 Agent 在宿主机原子更新的单行文件，文件必须为当前用户所有，权限 0600 或 0400。该变量优先，不回退环境值。切换来源后重新执行 scripts/docker-openai up。只读取本地输出，不传递 Vault 管理令牌。外部 Agent 配置和[本机 Vault](../vault/README.md)只能选其一。启用本机 Vault 后由其提供密钥。

会话进程每 20 秒检查一次源文件，发生变化时原子更新内存卷。运行中发现文件缺失或权限过宽，会尝试删除当前卷内凭据，直到源文件恢复。若会话进程退出或 Docker 不可达，不能保证旧密钥即时失效，需要在供应商侧撤销。网关每次发起推理及嵌入前读取最新文件，在途请求不重放。

备用环境空闲时可用 bash deploy/docker/roll-gateways 按 peer、gateway 顺序更新网关。bash deploy/docker/roll-gateways check 只检查入口和两个网关各自观察到的工作节点数。更新时可能产生单侧指标空档，保留所有原始采样。

## 本机运行组件

工作节点迁移后由 Kubernetes 管理，原两台 Docker 工作节点不再创建。保留 Docker 应用栈及独立 Vault，原生长测所用数据库和监控另行管理。临时 [Patroni 验证集群](../ha/README.md) 每次演练后自动清理。

## 长测故障排查

Docker 采样每次分别记录 ready_ms、metrics_ms、freshness_ms 和 issues。入口失败时仍采集双网关数据。看到 ready:http_503 时，按 UTC 时间对齐入口就绪数、HAProxy 主库状态和 Patroni 日志。保留原始失败样本。仅当当前日志属于本轮且采样进程已退出时，使用 python3 scripts/soak.py --docker --resume 按原始首样本和既定时长续跑。新一轮应先归档原文件。权限压测由 scripts/endurance 独立运行，因网关降级停止后须从新的一轮计时。

## 网关连接隔离与过载保护

每个共享网关使用 4 个调度连接、1 个心跳连接和 1 个独立就绪检查连接。就绪检查仍需有效策略及数据库响应。新提交、GET 和领取最多等待 350 毫秒获取连接，续租和提交结果保留原有事务预算。

nexus_admission_limit 表示当前网关推理并发上限，初值 8。每秒观察业务连接池。连续两次满载或出现获取连接取消时将上限减半，最低 2。连续五次平稳时恢复一个名额，队列容量随上限调整。在途请求自然完成，超出等待预算的推理请求返回 429 和 Retry-After。不会延长策略有效期或重放模型请求。

运行真实连接隔离测试前加载本机环境，执行 `(cd gateway && NEXUS_TEST_POOL=1 go test -race -run 'TestPoolIsolation|TestPressureDrainAndRecover' -count=1)`。测试只占用自身创建的连接，不耗尽服务的在线连接池。

### 登录恢复、告警与按需分析

登录成功复用首次权限查询，刷新时重新校验。等待超过 3 秒可以重新加载或退出。401、403 请重新登录并核对项目授权。其余首次工作区请求故障可以直接重试。管理员在「服务目标」搜索网关与运行组件告警，可通过事件页面认领。旧版 alerts 接口默认只返回网关组，传入 runtime=true 扩展范围。

费用页可以读取最近 30 个 UTC 自然日的 OpenAI 快照。在仓库根目录使用本机 Docker Desktop，首次安装嵌入式 ClickHouse 查询引擎，后续只需执行最后一行。

```sh
python3.11 -m venv .local/chcheck
.local/chcheck/bin/python -m pip install --no-deps --only-binary=:all: chdb==3.7.2
nice -n 15 .local/chcheck/bin/python scripts/analytics.py docker native
```

两个环境各自从本机 PostgreSQL 只读提取，单独更新时仅传 docker 或 native。数据可能同源，禁止相加。读取范围只包含用量、耗时、模型、项目、日期、状态和估算金额。单线程聚合后核对请求数、输入输出 Token、已估算数和金额，超过 25 万笔或快照达到 4 MiB 时保留原报告。费用以账本为准。未生成时隐藏，生成后页面每分钟重新读取，生成时间以页面标注为准。控制面只向有项目访问权的管理员返回该项目快照。

加载本机测试环境后，在 nexus-console 目录分别执行 node session-test.mjs、node loading-test.mjs 和 node analytics-test.mjs。默认访问 Docker，追加 native 测原生入口。分析测试需先生成快照。

### 登录性能和故障验证

控制台请求 `POST /admin/v1/session?bootstrap=true`，返回会话 id 与当前身份 identity。没有可用项目时返回 403，旧版不带参数的请求仍只返回 id。浏览器只预载首页组件代码，项目请求必须带新会话，刷新继续读取 tenancy。控制面不可达时边缘认证返回 503，明确的无效凭据返回 401。

在项目根目录构建完成后，用 `python3 tests/edge_unavailable.py` 启动隔离的本地边缘进程并验证离线行为，测试结束后自动退出。两个入口都已运行时，可以用以下命令验证权限及测量登录耗时。

```sh
( . scripts/env.sh && python3 tests/session_bootstrap.py )
( . scripts/env.sh && cd nexus-console && node login-timing.mjs )
```

每个入口依次创建五个独立浏览器上下文，记录从提交到收到会话响应、到首页实时区域可见的毫秒数，逐次撤销会话。结果受本机负载和浏览器等待开销影响。不会发起模型调用。

### 控制面切换与验收

本机 Docker 在共享网络空间内保留 19101，由两个独立的 HAProxy 进程共享监听，转发到 19134 和 19135。两台控制面共用 PostgreSQL 会话和业务库，按最少连接分流。健康检查连续失败两次摘除，连续成功两次重新加入。只在建立连接失败时改投一次，已发送请求失败时不重放。两个实例共享宿主机、网络命名空间与数据库，宿主机或入口整体中断仍会影响可用性。

每台控制面的 Hikari 池最少保留 2 条空闲连接，上限 8 条，合计最多 16 条。内部请求、写入和普通管理请求在每个代理到每台实例仍为 3 条，排队上限 400 毫秒。身份、首页、费用 GET 单独排队，同一方向上限 10 条、等待 800 毫秒，复用相同的健康检查。控制面仍会逐次核验权限，只合并同时到达且条件相符的查询。连接总数不会随 HTTP 并发扩容。健康探测和后台任务也使用同一连接池。网关业务池连续两个一秒窗口出现满池或每窗至少两次等待且平均达到 50 ms 时收缩并发，取消获取会立即收缩，连续五次平稳恢复一个名额。按节点查看 nexus_pool_wait_seconds_total 和 nexus_pool_wait_total 的增量。

首次从单控制面升级要让出 19101，预留维护窗口。后续已启用双实例且数据库变更兼容时，先构建镜像，再用 scripts/docker-openai roll-control 逐台更新空闲备用环境。整套 up 可能同时重建两台。演练会真实重启两个控制面，逐台检查入口、策略确认和恢复耗时。仅在本机 Docker Desktop、无活跃密钥和任务且预算归属为 native 时执行。

```sh
( . scripts/env.sh && python3 tests/control_failover.py )
python3 tests/soak_diagnostics.py
python3 scripts/soak.py --docker --control-ha
```

最后一条默认采样 24 小时。独立记录 .local/control-ha-soak.jsonl，检查原有双网关指标、两个控制面各自的采集状态、事件交接心跳和连接超时，记录池等待数。已有记录需归档或追加 --resume，恢复不清除历史异常。间隔超过采样周期的 1.5 倍记为缺口。存在异常或缺口时退出码非零。30 秒采样无法证明更短的中断从未发生，切换时间以单独演练为准。

### 控制面换版的心跳检查

本机双工作区使用 `scripts/release-idle.sql` 核对有效密钥、排队或运行中的评测、待执行或已被领取的批次。原生控制面在预热前和接流前各检查一次，第二次检查失败时回收本次预热进程，主端口不变。Docker 在更新各实例前检查。空闲检查只反映查询时点，换版期间仍应避免启动新任务。

`scripts/docker-openai roll-identity`、`roll-control` 和 `scripts/roll-native-control` 逐台检查进程。原生先确认本机进程、监听端口和登录配置。Docker 从 Compose 选定的容器内读取对应凭据。连续三轮策略和预算一致才继续，Docker 还需确认两台网关均在线。监听未就绪、连接超时、502、503 或 504 在限定窗口内等待，稳定计数重置。

遇到 401、403、429、重定向、无效响应或预算不符，立即停止当前换版。先确认本机登录配置、账号锁定状态、预算归属和正在服务的路径。禁止通过重复换版试密码或切换账号。已有 `.local/standby.active` 时保留为原生主站临时服务的控制面，按原生回切流程核实正式端口后再切换。

### 管理入口换版

在本机空闲环境打包最新的 edge JAR 并构建匹配的 Java 镜像。初次升级需先部署新 Web 配置并重启一次原生预览，两端公开的 `/admin/v1/sso` 都应返回响应头 `X-Nexus-Edge: main`。未支持此头时换版在启动预热进程之前中止。镜像内的控制面包和站点也有变更时，按[身份部署顺序](../../docs/AUTH_PLATFORM.md#部署与复验)逐一处理。管理入口单独换版无需重启推理入口、网关或工作节点。

```bash
scripts/roll-edge docker
scripts/roll-edge native
scripts/docker-openai verify-release --json
```

命令只适用于已初始化的本机双工作区。预算需仍归原生。操作与预算切换、控制面升级互斥。预热使用当前工作区同一控制面、同一认证策略和固定回环端口 19140。核对进程对端口的所有权、包摘要、公开登录配置与认证心跳后，当前工作区代理才开始交接。代理不接受请求提供的地址，不重试写入。验证预热路径三次，重新核实无有效密钥、评测和批次，再重启 19100。停止接入的 JVM 等待已接受的写入完成。原端口验证通过后才回切并回收临时进程。两端互不转流。

预热失败时原进程保持运行。原端口重启失败时保留预热进程，先检查运行包、端口、认证与控制面，再对同一候选执行 `scripts/roll-edge docker --resume` 或 `scripts/roll-edge native --resume`。该命令重新核对进程归属、版本、路由和空闲条件。遇到鉴权拒绝、预算变化或归属异常应停止换版并排查原因，不得改用其他账号、直接删除标记或强停进程。首次装载路由、替换 Web 镜像、单一推理入口进程自身换版仍需维护窗口。

### 网关排空与入口切换

在两端完成换版后运行 `scripts/docker-openai verify-release --json`。此命令只读本机 Docker Desktop 的编排服务名、容器状态和平台镜像清单、集群工作节点、应用文件散列、进程身份及 HTTP 静态文件，不加载模型密钥。任一缺项或版本偏差都会返回非零。镜像索引有变、运行平台内容相同的服务单列在 `same_platform`，无需为构建证明变化重启服务。两个代理各自的回环端口上，`/ready/console` 必须报告两台可用控制面。独立治理服务按实际挂载包校验，基础设施容器核对运行状态和无日志配置。发布核验与功能检查 `scripts/docker-openai verify` 分开执行。

在工作区完成 Maven 打包且本机已有 PostgreSQL、Java、代理与任务镜像后，用 `python3 tests/edge_capacity.py --proxy --burst` 复验双控制面。测试在独立无外网命名空间内加载当前的两个 JAR 和代理配置，不用工作区凭据。依次同步发出 50、100、200、500 个请求，检查账单、授权、连接池超时和移除一台控制面及代理后的恢复。单控制面对照去掉 `--proxy`，使用本机专用测试数据库发行包。若打开文件数偏低，先在测试终端运行 `ulimit -n 4096`。

两个代理使用同一 Linux 网络命名空间的端口复用，分别在 19136、19137 检查自己的后端状态。代理接收 SIGUSR1 后停止接入并等待现有连接退出，单个代理退出时另一个仍可建立新连接。突然终止或宿主机故障仍可能中断在途请求。首次升级旧的单代理时先启动 control-router-peer，再更新 control-router。使用 `( . scripts/env.sh && python3 tests/control_failover.py --routers )` 验证。

网关容器使用 SIGTERM，先撤销就绪信号，给入口 1.2 秒完成摘除，然后最多等待 38 秒排空。直接重启时只剩单台承接流量。用下面的预热流程保持两个可选节点。新快照以项目所属租户分组，每租户最多使用一半的等待队列，既有总并发和预算约束保留。旧快照按项目限制。

管理员可在依赖拓扑和故障诊断页查看网关与控制面连接池数据，以及主库当前账号的活跃查询、慢查询、锁等待和空闲事务。不返回 SQL 正文或主机标签。运行 `python3 scripts/soak_report.py` 汇总本轮长测，返回 2 表示窗口未完成，1 表示完整窗口有异常，0 表示完整通过。历史计数器缺失不能作为连接超时证据。

### 滚动更新时保留两个接流节点

仅适用于 Docker Desktop 空闲备用环境。首次部署先更新 ingress 以识别临时副本，入口进程自身更换仍需维护窗口。后续构建新镜像后在仓库根执行 `bash deploy/docker/roll-gateways`。单独演练用 `bash deploy/docker/roll-gateways drill`，会逐台重启并核对未认证模型列表请求被拒绝、入口就绪数保持为 2、备用网关确有分流。直接运行 `python3 tests/gateway_roll.py` 保留旧版无预热对照方式。

更新与预算切换共用锁。确认无有效密钥、在途批次和评测后，临时副本 C 在共享网络的 19138 端口预热，独立使用 spare-events 事件卷。入口只在 A 或 B 不可用时选择 C。C 不替正式节点确认策略。工作节点、策略、数据库与备用环境检查通过后才可接入。入口指标 nexus_gateway_spare_ready、nexus_gateway_spare_serving 和 nexus_gateway_spare_routed_total 分别表示预热就绪、进入可选集合及转发尝试次数。正式网关就绪后自动回收 C，保留事件卷。若异常退出保留了 C，先修复正式网关，通过 `bash deploy/docker/roll-gateways check` 后核对容器归属再停止和移除 spare。不要直接清空事件卷。

### 发布期间双端采样

在另一个终端运行 `scripts/nexus cutover 300`，看到采样启动后执行换版。交互终端可按回车提前结束。独立并行读取两套工作区的管理心跳与推理入口就绪数，每秒一轮。仅读取现有登录方式的心跳账号。遇到 401、403、429 或预算异常立即停止。命令不写文件，结束时输出每个入口的状态计数、成功请求 P95、采样轮数和超过 1.5 秒的缺口。单网关、未同步和连接异常均会令命令非零退出。结果只适用于观察到的时点，不代表亚秒时段或真实模型调用。

换版后使用 `scripts/docker-openai verify-release --json` 确认两端实际回到 19100，并且无未回收的控制面交接标记、管理入口进程或临时容器。它还检查容器与运行包版本。运行中出现交接提示时先核实换版是否完成。

### 逐秒可用性记录

运行 `( . scripts/env.sh && python3 scripts/availability.py )` 开始独立 24 小时采样。按[本机登录方式](../../docs/RUNBOOK.md#双工作区只读诊断)只读检查项目 2 的策略心跳，同时读取 Docker 推理入口就绪数。统一登录使用已有应急 admin，其他模式使用 team。认证拒绝或限流时停止，禁止换号重试。仅保存采样时间、状态和耗时，拒绝重定向。若授权失效自动退出，已有 .local/availability.jsonl 需先归档。执行 `python3 scripts/availability_report.py` 查看摘要，追加 --watch 每分钟原子更新 .local/availability.report.json，直至窗口结束。返回 2 表示未完成，1 表示完整窗口有异常，0 表示通过。

单节点、策略未同步与 HTTP 错误分别记录，采样间隔超过 1.5 秒视为缺口。异常到下一次成功的时间是恢复估计，缺口两侧不连接推断。逐秒检查无法证明亚秒故障不存在，也不包含真实推理。30 秒资源长测及其原始异常仍独立保留。
