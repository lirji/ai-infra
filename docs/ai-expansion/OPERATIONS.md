# 企业 AI 拓展运行指南

> 本页说明已有命令。解读结果前先看[五个已复现反例](delivery/REGRESSION.md)及[逐项完成度与后续开发](delivery/README.md#assessment)，尤其是重开归因、工时、评审、样本量和模型登记的限制。

[设计与排期](IMPLEMENTATION.md) · [验收要求](ACCEPTANCE.md) · [唯一进度记录](../../CODEX_PROGRESS.md)

仓内已提供工单及费用导入、管理查询、控制台入口、三种语言聊天客户端、网关覆盖统计和离线复核工具。各项运行范围见下表。命令在仓库根目录执行。开发夹具不算正式数据。业务裁决、生产授权、模型出口和资源调度的审批链维持原状。

## 用合成工单核对结果

在新临时目录运行以下命令。第一条 Python 命令会创建三个来源的脱敏导出、步骤页和 I07 快照，并显示单独执行复算的参数。

```bash
tmp="$(mktemp -d)"
python3 -B tests/task_export.py "$tmp/t42"
python3 -B scripts/task_value.py "$tmp/t42/value.json" "$tmp"/t42/archive/*/1.json \
  --project 1 --pin 09cca7dea3eda922c84023c34cc25bf2fe9ee53a523124bfcd27d1803cd1c634
```

这份样例刻意缺少可比财务基线。应看到 1 个工单、2 个步骤、1 个独立解决、已知费用 0.012 USD、ROI 为空、FINANCE_GAP 和退出码 1。样例摘要仅适用于此固定生成器。真实使用时从独立上游取得冻结摘要，不能现场为收到的包自行背书。

完整链路可用 `mvn -q -pl control package` 后执行 `python3 -B tests/reports.py`。需已安装 JDK 21、PostgreSQL 临时实例工具和 psql，非默认路径时设置 NEXUS_TEST_PG_BIN，并将 psql 所在目录放入 PATH。测试仅在临时实例登记授权。双 JVM、异值、历史缺页及修订冲突另见 [数据库用例](../../tests/task_value_db.py)。

### 受限导入与回退

1. 先按 [I07 导入程序](../../scripts/task_cost_import.py) 产生受限快照，核对实例、项目及租户。当前 I07 小窗每类最多 500 行。步骤页按 [步骤契约](CORE.md#a01) 输出，单页最多 500 行、8 MiB，整个步骤包最多 32 MiB。只使用受控只读目录和独立作业身份。
2. 按 [样例](../../tests/task_export.py) 提供 `task-value/1`。snapshot 为 I07 快照字节摘要，version 为 I07 核算版本。steps 固定来源、项目、应用、映射、覆盖截止、页数、末页摘要、位点与累计条数。handling 单独给出来源、修订、覆盖及人工事件。finance 可为空，有值时以纳美元计入工具、增量设施、分摊、人工、对照基线与投入。人工实质处理与质检分开。可选 receipts 的字段见[查单反例](../../tests/task_value_cases.py)，原尝试必须与未知事件和独立回执一致。
3. 默认只复算。显式传 `--append-after N` 才会使用控制面打包产物连接回环 PostgreSQL。先核对目标库已按 Flyway 执行 V58–V60。由受限作业环境注入 TASK_DB_PORT、TASK_DB_USER、TASK_DB_NAME、TASK_DB_PASSWORD。首次 N 为 0，其后填同一项目、应用和窗口的上次修订。不要通过浏览器暴露作业。导入输出 0 为待复核，1 为待补齐，2 为输入、连接或提交异常。1 也可能已追加，检查 revision。丢失回执时保留原命令重查，禁止改号重发业务操作。
4. 目前每次重算一个应用、一个步骤生产者和一个完整小窗。原件、末页承诺和重建依据继续由受限归档保存。数据库同事务保存指纹、工单、时间线和费用汇总。历史事件不可删减或改值，重复导入保持原修订。禁止把不同来源混成同一事件流。停用时先停止导入再撤销对应 feature_grant 授权，保留历史。没有公共导入端点或自动部署。
5. 授权默认空。管理端在原项目权限之上校验当前租户、登录主体、应用、动作和授权期限。工作区 TASK_READ 可在请求明细中选择“查看工单步骤”，输入应用和工单引用。财务 COST_READ 可在费用对账中选择“核算工单费用”，输入应用和完整 UTC 创建日范围。示例应用 support、工单 t42、起止日均为 2027-01-01。没有财务基线时不显示收益。

管理路径均相对于 `/admin/v1/projects/{p}`。列表 `GET /tasks?app=support&limit=20` 可加 taskRef 或 state，最近 1–50 条。详情 `GET /tasks/{id}?app=support` 返回运行分组所需的步骤。费用 `GET /ops/billing/task-costs/value?app=support&start=1798761600&end=1798848000&basis=confirmed` 按 UTC 秒左闭右开，最多 31 天，可加 version 指定历史摘要。最新待核时不退回旧结果。

## 离线复核命令

```bash
scripts/nexus review-export input.json --grant approval.json --pin "$APPROVAL_SHA256" --project 1
```

输入为 `expansion-review/1`，包含 schema、project、kind、purpose 和 data。独立登记为 `review-grant/1`，包含 schema、project、kind、purpose、enabled、expires 和 inputDigest。expires 为 UTC 秒，inputDigest 为输入原始字节摘要。读取前及输出前核对登记。运行者须已有受限导出的使用权，文件核验无法替代在线授权。输出可能包含任务引用，仅在原批准范围使用。退出码 0 表示可交人工复核，1 表示 HOLD，2 表示输入无效或登记不匹配。命令不提供发布、切流或执行模型的权限。可运行 [入口测试](../../tests/expansion_cli.py) 检查摘要漂移和过期。

| 工作项 | 当前入口或 kind 与输入样例 | 仍需独立完成的工作 |
|---|---|---|
| A01、A05 | 上述导入和管理接口，[步骤与费用](../../tests/task_value_cases.py) | 真实操作键、逐请求账单和人工来源，增量页锁与恢复，跨窗绑定、分页及大规模验收 |
| A02、A03 | [refund、impact](../../tests/refund_policy.py)。refund 需登记 view 和预授权召回轮次，impact 核对既有 TRACE 或 SANDBOX 双侧输出 | 知识仓正式规则登记、流中撤权、影响反查与受控在线双跑 |
| A04、A06、A13 | [failures、generate-dev、paired、draft](../../tests/quality_cases.py)。分别接收信号和审批历史、已审期限、成对盲判、模板与候选 | 人工复核队列、正式独立题族和灰度发布。变量检查不证明文本安全 |
| A07、A14、A15 | [context-plan/1、route-coverage/1、engine-samples/1](../../tests/inference_cases.py)。data 保留子协议 schema。网关暴露 nexus_router_coverage_total，reason 只计首个排除原因 | 应用真实分词、计价和复用机会，模型对质量、GPU 负载及功耗实测。统计不改选路 |
| A08 | [受限调用适配器](../../scripts/skills/bound.py) 在已有技能环境调用 versions 和 invoke，见[十一项绑定测试](../../tests/bound_skills.py) | 组织绑定提供方、隔离执行器及控制台目录。调用方必须提供实时授权函数 |
| A09 | [cost-change](../../tests/quality_cases.py) 需登记 billing 为 true，输入为同范围等长窗口的已授权费用行，精确分数单位为纳美元 | 目标系统指标覆盖、慢请求分段、事故独立裁决与解释时长对照 |
| A10 | [Python](../../sdk/python/nexus.py)、[Java 21 和 Jackson](../../sdk/java/NexusClient.java)、[服务端 TypeScript](../../sdk/typescript/nexus.ts)。见[三端共用夹具](../../tests/sdk_contract.py) | 应用仓接入、独立制品发布及真实业务兼容矩阵 |
| A11、A16、A17 | [memory、visual、graph](../../tests/knowledge_cases.py)。memory 需登记 memory 权限水位，graph 需 view 和 visible 中 node、edge、source 的规范摘要。visual 接收三个实验臂的结果 | 外仓持久化删除及冷恢复、受权图文页、视觉模型、真实双跳业务路径与边际收益 |
| A12 | [agent](../../tests/tool_receipts.py) 传 plan、checkpoint、manifest、events、domain，未知态仅查单 | 接入工作流持久化租约和真实领域回执，完整隔离三轮验证 |
| A18、A19、A20 | [collaboration、training、placement、recovery](../../tests/experiment_cases.py) 核对四臂结果、训练许可与回收量、站点排序与恢复事件 | 真实模型、数据和教师输出权利、检查点、独立故障域演练与可回迁证明 |

SDK 使用固定项目和配置源，调用 discover 取得能力，validate 校验待发请求，chat 接收普通结果或流式回调，lookup 只核对原操作计量。回调返回 false 停止接收。收到 PENDING 时保持原操作号，不自动发送第二个推理请求。估算按每百万 Token 纳美元单价上取整。客户端仅覆盖受测聊天参数子集，服务器仍做完整校验。
