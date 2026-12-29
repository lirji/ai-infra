# 服务目标、账本与评测

[运营控制台、万题评测和账单核对](SCALE.md)记录当前真实工作区的新增功能。

> 当前研发工作区使用 [OpenAI 真实模式](OPENAI.md)。下文涉及 mock、模拟副本和两次调用限制的步骤仅适用于独立测试环境或旧版冒烟。真实工作区使用 scripts/verify --live。

## 开始使用

首次使用按[运行手册](RUNBOOK.md)安装依赖，执行下列命令。需要 Docker Compose 和本机可用的 19115、19116 端口。已有旧版本服务时用 restart 代替 up，让 Java、Go 和 Flyway 迁移一起生效。

```sh
scripts/nexus build
scripts/nexus metrics
scripts/nexus up
```

登录[控制台](http://127.0.0.1:19104/)，通过顶部选择项目。团队成员只能查看授权工作区的服务目标、费用和评测结果。全局告警及发起模拟评测要求管理员身份。监控栈独立于业务进程，执行 `scripts/nexus metrics-stop` 不会停止推理网关。

## 请求从哪里变慢

1. 在[服务目标](http://127.0.0.1:19104/#/health)查看最近 24 小时请求成功率和首字延迟 P95。成功率分母是成功与失败之和，取消、未知终态单列。首字延迟使用有计时的成功记录，通过 PostgreSQL 离散分位数计算。每项至少 20 条才判断是否达标。当前演练目标分别为 99% 和 3000 ms，失败余量按当前样本数取整计算。未入账的准入前拒绝不在此范围内。
2. 在[请求记录](http://127.0.0.1:19104/#/usage)展开请求。管理员点击“查看链路”，或将链路编号粘贴到 [Jaeger](http://127.0.0.1:19115/)。先看 gateway.request 和 model.chat，发生共享准入时再看 control.reserve。control.usage 由异步投递生成，可能在父请求返回后才出现。多个投递跨度可以对应同一笔幂等记录。
3. 在 [Grafana](http://127.0.0.1:19106/d/nexus) 对照网关计数器。名为 Jaeger 的数据源可以直接按编号查找链路。普通上游仅观察到客户端耗时，无法由此判断 OpenAI 内部排队或 GPU 利用率。

Go 使用 OpenTelemetry SDK 批量发送 OTLP/HTTP。Spring 使用 Micrometer Tracing 与 OTLP。接收端仅发布到本机 19116。网关沿用有效的 v00 链路编号和采样标志，未采样请求可能查不到跨度。导出队列有界，出口异常或进程重启可能丢失观测数据，不影响 PostgreSQL 用量事实。追踪不主动写入提示词、回答、原始密钥或认证头。Jaeger 在内存中保留最多 5000 条链路，重启清空。Jaeger 与 Prometheus 本地端口没有项目级访问控制，禁止直接暴露到共享网络。

## 告警

[Prometheus](http://127.0.0.1:19105/alerts) 每 15 秒检查全局规则，管理员页面同频刷新。告警仅本机展示，不外发消息。规则读取失败时界面提示不可用。

| 规则 | 触发条件 | 持续 | 排查入口 |
|---|---|---|---|
| NexusGatewayUnreachable | 无法采集网关 | 1 分钟 | 19102 进程、Docker 主机网络 |
| NexusPolicyExpired | 策略时钟为零 | 30 秒 | 控制面健康和网关同步日志 |
| NexusErrorRate | 5 分钟有效请求至少 20 次，失败率超过 1% | 2 分钟 | 上游状态、版本、熔断 |
| NexusUsageBacklog | 待上报记录超过 100 条 | 2 分钟 | 控制面写入、磁盘和冲突记录 |
| NexusWorkersOffline | 有任务且无工作节点 | 30 秒 | 工作节点进程、心跳 |
| NexusBatchDelayed | 等待批次创建超过 5 分钟 | 1 分钟 | 排队与限额 |
| NexusLeaseChurn | 5 分钟回收至少 3 次 | 30 秒 | 续租与数据库延迟 |
| NexusBatchUnknown | 新增未知结果 | 15 秒 | 按请求核账 |
| NexusUsageIsolation | 存在隔离文件 | 15 秒 | 账本、冲突及异常文件 |
| NexusUsageAge | 最老补报超过 120 秒 | 30 秒 | 控制面和存储 |
| NexusVectorErrors | 向量错误增加 | 15 秒 | pgvector 和嵌入配额 |
| NexusReleaseFailed | 未用预留释放失败 | 15 秒 | reservation 和用量记录 |
| NexusRollback | 当前版本由自动回退产生 | 15 秒 | 候选版本失败窗口 |
| NexusEmbeddingBurst | 5 分钟新增超过 5000 Token | 15 秒 | 核对嵌入来源 |

项目 24 小时统计与全局 5 分钟告警窗口不同。规则测试使用模拟时钟，不需要制造真实供应商故障。

## 成本归因

[成本分析](http://127.0.0.1:19104/#/cost)按 7 天或 30 天汇总真实 OpenAI 请求，使用 UTC 授予日，历史无预留记录按接收日。表格分模型显示输入、缓存、输出、计价覆盖率及费用。缓存节省按缓存 Token 乘以普通与缓存单价之差折算。无法计价时保留空值，图中橙色表示当天有未估算记录。当前日预算同时包含结算估值和预留，达到 80% 提醒，达到 100% 显示耗尽。具体预留条件见[网关治理](GOVERNANCE.md)。

30 天外推按所选区间内已结束自然日的日均值乘 30，无请求的日期按零计。至少需要三个有请求的完整日期，已结束日期中任何一笔不能计价时不外推。该数字只用于容量规划。新部署期间的数据覆盖可能不足，未包含合同折扣、税费和供应商账单调整。

## 评测与复现

[模型评测](http://127.0.0.1:19104/#/eval)保存最近 20 轮的选择入口。历史样本留在 PostgreSQL。

- mock-format-v1 使用三个固定合成输入，分别检查问候开头、模型名称、句末标点。对同一模拟引擎依次限制输出为 2 和 8 个片段。每轮 6 次请求，固定访问本机 19103。单控制面一次仅执行一轮，异常时不写半轮结果。不会调用云端或改变在线路由。
- openai-ok-v1 由[双模型联调脚本](ROLLOUTS.md)在显式真实模式下记录。每种模型一条固定短句。脚本拼接内容并检查正常停止及去除首尾空白后是否精确等于 OK。受信脚本上报布尔结果及请求编号，控制面校验项目、模型、测试密钥标签、成功终态和十分钟时限。费用、耗时和版本取自已入账请求。重复导入返回 409，两条记录在同一事务写入。结果用于验证回复格式，不能代表通用能力、吞吐或模型排名。

## 接口和检验

| 接口 | 说明 |
|---|---|
| GET /admin/v1/projects/{p}/insights?days=7 | 项目只读快照，days 仅 7 或 30 |
| GET /admin/v1/projects/{p}/alerts | 管理员读取全局规则状态，不返回原始标签或查询 |
| POST /admin/v1/projects/{p}/evaluate | 管理员发起模拟评测，要求 X-Nexus=console |
| POST /internal/v1/comparison | 服务令牌鉴权的双模型结果导入 |

```sh
scripts/verify
source scripts/env.sh
python3 tests/monitor.py
python3 tests/tracing.py
docker run --rm -v "$PWD/monitor:/checks:ro" -w /checks --entrypoint /bin/promtool prom/prometheus:v3.5.0 test rules rules-test.yml
```

完整回归会重启开发服务。监控和追踪测试需要已启动的监控栈，后者向验证项目发起一条模拟请求，核对同一链路的父子跨度和敏感字段。所有命令串行执行。

## 按请求区分登录和授权耗时

管理入口向控制面预检身份时，WebClient 使用同一个观测注册表。按 trace ID 找到 Edge 请求后，沿 Spring Security 过滤器向下查找 `http get /admin/v1/identity`。前端登录、预检和工作区请求可能是不同的 HTTP 请求，不能靠相邻时间戳推断同一请求。

| 名称 | 解释 |
| --- | --- |
| `nexus.session.lookup` | read=database 发起查库，coalesced 等待同批结果，unknown 表示失败时未进入读取。等待者没有自己的 SQL 跨度 |
| `nexus.mapper` | statement 为静态 Mapper 标识，耗时含连接获取、数据库等待和映射，不等价于数据库执行计划耗时。无父观测的后台作业保留原慢调用统计 |
| `nexus.auth.context` | 中央主体解析，含准入、网络、有限重试和响应解析。outcome 区分拒绝、容量、超时及依赖错误 |
| `nexus.auth.scope` | 项目级权限对照，含队列和 SDK 请求。仅启用中央权限且存在有效身份证明时出现 |

测试先执行 `mvn -q package`。具备本机 Java、jobs、PostgreSQL、Jaeger 测试镜像时，`python3 -B tests/control_context.py` 在临时断网环境分别验证虚拟线程、平台线程和 Edge 的父子关系、角色隔离及凭据未出现在测试轨迹中。此处使用合成登录，不能证明外部身份平台已启用追踪。

`python3 -B tests/edge_capacity.py --check-slo` 使用临时双代理和双控制面，分 50、100、200、500 并发各至少八轮。500 档每轮 500 次均须成功，按未舍入耗时的第 475 个值判定 P95 ≤ 1500 ms。诊断轮单独执行。普通 CI 验证边界与轻量入口，正式压力检查依赖本机镜像，需独立运行。

容量对照可运行 `python3 -B tests/edge_capacity.py --check-slo --skill-samples --c1-only`。此选项仅对临时双代理网络中的 Edge 和两台控制面 JVM 生效，固定使用 `-XX:TieredStopAtLevel=1`，其余请求和阈值与原专项相同。原始样本与默认轮分别保存和复核，不能互相抵扣。首次对照未通过，保持常驻配置不变。
