# OpenAI 真实工作区

[路由放量条件与严格输出验收](ROUTE_QUALITY.md) · 批次绑定、故障恢复、独立题和 PostgreSQL 参考答案。

[最新本机验收与接入准备](RESILIENCE.md) · 隔离主备演练、5 个监控目标、18 条规则、开放题盲评与多轮窗口。

[四阶段升级与真实验收](PLATFORM_V2.md) · 双网关入口 19120、共享批次、真实评测、路由、缓存与预算。旧版单节点说明以此为准。

## 运行与费用

先在当前终端安全注入 OPENAI_API_KEY。不要把密钥写进仓库或命令参数。执行以下命令。

```sh
scripts/nexus build
scripts/nexus openai
scripts/nexus status
```

访问[本机控制台](http://127.0.0.1:19104/)，用 admin 登录研发项目，在访问密钥页签发项目密钥，等待同步后进入在线调试。首次从全量模拟绑定切换时发布 GPT-4.1。已有 OpenAI 绑定保持不变，控制台可以选择 GPT-4.1 mini。正常 up、restart 使用 OpenAI，缺少环境凭据时失败。只保存 .local/openai-profile 标记，不写供应商密钥。stop 停止业务栈，保留账本和批次。严禁在并发发布时执行评测。

- 项目 1 的有效推理密钥能产生真实费用。团队项目 2 保留原历史和权限，推理及批次提交拒绝，不自动外发。真实模式停止三个本机模拟服务，禁用模拟评测、模拟副本实验和非 OpenAI 发布。Kubernetes 算力中心是独立实验环境，不承担 OpenAI 请求。
- 聊天 API 最多 32 条消息，正文合计 16 KiB、最大输出 2048 Token，控制台单次及流式默认 1024。每批最多 16 条、每条 2048 字节，控制台每条最大输出 512。只在标准 OpenAI 工作区解除两次冒烟限制。流量管理的日预算为 0 表示不限额，严格配额按项目设置执行。实际费用以供应商账单为准。
- 显式开启向量匹配时，符合条件的问题还可能发送给 text-embedding-3-small。每项目 UTC 日限额 20000 Token，独立计量。新环境首次启用前执行 scripts/nexus calibrate。完整回答才可存入缓存，length 截断或计量缺失不能命中。向量命中时保留 RPM，释放生成预留。
- 服务令牌、项目密钥和供应商密钥各自独立。项目只发送用户主动提交的输入和公开测试样本，历史数据不自动发送给模型，已完成的旧批次首次启动时迁入共享库。批处理结果未知时查请求号和预留，不自动重发。

## 验收入口

| 命令 | 范围与副作用 |
| --- | --- |
| scripts/verify --live | 真实路径综合回归。需监控栈、向量校准和 Chrome。临时新建隔离数据库验证并发与权限。真实请求包括追踪、两次检索、两条批处理、两个宽度浏览器，按实计费。无需切换模型 |
| python3 tests/rollout.py --openai | mini 普通和 full 流式固定短句各一次，写入模型评测 |
| python3 tests/rollout.py --paper | 两个模型各答一份 12 题试卷，格式不合格单列。完成后可在控制台模型评测查看 |
| python3 tests/live_load.py | 真实混合负载，共 17 次生成，两项异步与 1、4、6 路交互并发，单独报告严格回复率 |
| python3 tests/rollout.py --quality | 12 个独立问题，每题分别调用 mini、full、自动路由，合计 36 次。保存匿名逐题指标到 .local/quality-*.json |
| cd nexus-console && node paper-test.mjs | 只读验证已入账试卷的手机和桌面布局 |
| scripts/verify | 仅供独立 CI 环境的故障注入及兼容回归。真实工作区会拒绝执行，不把故障数据混入真实结果 |

运行 Python 和浏览器脚本前先在项目根目录的子 Shell 中加载 `. scripts/env.sh`。三组 rollout 测试临时更换项目 1 的发布版本，使用新密钥形成稳定组和候选组，完成后撤销临时密钥，仅在路由仍归本次测试时恢复原模型。发生中断先核对当前版本、密钥和账本。

## 权限和对账

管理员保留两项目权限，team 保留项目 2 操作权限。可选 VIEWER_PASSWORD、FINANCE_PASSWORD 至少 16 字符，在启动时同时提供给 edge 和 control。两个账号只用于 API，未配置时不创建。viewer 只能读取项目 2 的 GET /admin/v1/projects/2/overview，finance 只能读取其 GET /admin/v1/projects/2/ledger?day=YYYY-MM-DD。项目 1 账本由 admin 查询。全局告警只向管理员提供。

生成账本按 UTC 授予日查询，缺失估算的请求保留预留与未知状态。将上述 ledger 返回的 JSON 存放在 .local，供应商按日汇总的 CSV 列为 day,project,model,kind,currency,usd，kind 使用 chat 或 embedding。项目映射必须由账单拥有者确认。嵌入明细来自独立库 embedding_usage，按请求关联，未知 Token 不得填零。执行 `python3 scripts/reconcile.py .local/ledger.json .local/invoice.csv` 输出 matched、difference 或 incomplete。只读工具不会修改账本，重复、缺失、跨项目、未结算和币种异常不能通过。没有真实账单时只能验证算法和内部一致性。

## 发布边界

V9 只新增两张共享调度表，保留旧批次库。共享协调器切换步骤见[进阶操作](ADVANCED.md)。回退先停止外发并排空请求，保留日志和账本，不启动旧模拟配置接替真实请求。远程 CI 模板不接触供应商密钥，不部署生产。

## 实时驾驶舱和故障排查

管理员在「运行总览 → 全局实时驾驶舱」查看过去 15 分钟所有项目已入库的决策。缓存复用占比分母包含全部请求，不能直接用来衡量符合缓存条件的问法命中率。无流量时 P95 与复用占比留空。每 10 秒更新业务汇总和节点快照，两者采样时间独立。

历史分析每分钟刷新一次。近 24 小时按采样时间向前分为 24 段，切换请求量、错误量、命中量与成功请求 P95 可查看每小时数据。状态、来源、路由各自按同一窗口的决策总量计算占比。模型对比包含缓存请求，不能据此直接比较上游生成速度。

费用取 OpenAI 生成对账明细，按生成开始时间统计，和网关决策的落库时间及覆盖范围不同。近 24 小时费用仅加总已估条目，待核预留单列。预测沿用最近七个完整 UTC 日的均值，缺一天或存在未核价条目时暂停。嵌入费用不在该指标内。

心跳查询峰值包含连接获取、数据库往返和结果映射，预算归属读取峰值包含本地文件读取。二者可能来自不同请求。Docker 备用环境执行 `scripts/docker-openai roll-control` 时，在每台控制面内通过内置 team 账号读取项目 2 心跳。连续三轮确认版本同步且入口有两台就绪后才继续。账号无权限或探测持续异常会停止更新，保留现场供排查。

「运维中心 → 故障诊断」仅显示所选项目的决策日志。展开最近 20 条慢请求或错误，核对请求编号、链路、上游状态和最近 5 分钟内的前置变更。诊断规则优先采用上游错误，其次看限流与权限，最后按耗时占比检查排队、准入和响应头等待。变更时间接近和当前数据库负载不能证明历史故障根因。

## 本机备用环境网关换版

预算由原生工作区持有且 Docker 没有活动密钥、评测或批次时执行 `bash deploy/docker/roll-gateways`。脚本预热 C，依次更新 B、A，每台至少连续三轮通过入口、正式网关和工作节点检查。启动失败或 30 轮内未稳定时按逆序尝试一次镜像恢复，核对镜像 ID 和双机就绪。回滚成功仍以非零退出，表明升级失败。恢复只覆盖本次更新的网关镜像，配置、数据库、入口及共享 current 标签不变。再次换版前需重新构建或核实 current。

- 查看 `.local/gateway-roll.log` 及 `bash deploy/docker/roll-gateways check`。创建 `.local/gateway-roll.stop` 会在后续检查点阻止更新和自动回滚，不强杀进行中的 Docker 命令。未能恢复时保留 C，人工核实镜像、预算和正式节点后再清理备用容器和暂停标志。
- `bash tests/gateway_recovery.sh` 使用本机已有的 nginx 和 Prometheus 镜像，在无网络的独立 Compose 项目中验证暂停、第二台启动失败和两台回退。该演练不包含真实模型流量。
- 入口遇到探测或转发失败立即摘流，连续通过两次探测后重新接流。可查看 `nexus_gateway_isolations_total` 计数。转发失败不自动重放推理请求。

已构建 Linux 网关时，可在项目根目录独立验证入口恢复，不重启现有入口。

```bash
docker run --rm -i --network none --read-only -v "$PWD/.local/docker-build/go/gateway:/gateway:ro" python:3.12-alpine python - <tests/ingress_recovery.py
```
