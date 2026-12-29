# Chunking v9 第十六批实施与复验

2026-12-29 · [实施方案](../chunking-v9/READINESS_PLAN.md) · [详细设计](../chunking-v9/READINESS_DESIGN.md) · [实施清单](../chunking-v9/IMPLEMENTATION.md)

**继续使用 v8，v9 生产 HOLD。** 本轮允许用 GPT 验证合成材料，目标硬件仍暂缓。未替换常驻栈，未修改企业授权或生产数据。下表区分已实现的代码、实际跑过的路径和仍需独立验收的条件。

| 包 | 已实现或验证 | 剩余条件 |
| --- | --- | --- |
| R0 | [复核工具](../../scripts/v9_readiness.py)调用既有严格校验器，记录索引和批次两种摘要，拒绝旧版和混批 | 获准候选还要单独冻结制品、环境、数据及策略版本 |
| R1 | [只读核对](../../scripts/v9_history.py)按完整旧键跨批分组。逐字对比原始登记、任务和 IAM，核对所有者、其他获准者、同租户拒绝、跨租户拒绝和撤权前后。输出行号和原因 | 待独立历史登记、成员归属、删除水位及实际访问核验。QUARANTINED 是处置建议，脚本不改变访问权限 |
| R2 | [平台提交](https://github.com/lirji/langchain4j-platform/commit/f0a71c04b507e396be8fbac5cb72149942632c18)增加 V15 绑定、执行授权接口和 worker 复核。合成调岗转人工复核且外写 0 次，允许样例写 2 次并进入 READY。旧任务与超时分开处理 | 开关 `app.rag.v9.execution-identity-required` 默认关闭。待知识应用专用组织接口、同步身份及时效性联验，不能借用 commerce 身份 |
| R3 | [本地操作账](../../scripts/v9_operations.py)用独立 SQLite 文件验证审批和执行分离、失效、并发竞争、回执丢失、补记和恢复互斥 | 未接正式审批、外部不可篡改审计及目标旧写入方隔离 |
| R4 | [升级客户端](https://github.com/lirji/langchain4j-platform/commit/86a333a)并从成品 JAR 查依赖。独立验证 1.19.0 客户端和 1.19.2 服务端，253 项无失败或跳过 | 目标矩阵、升级回退和 Flyway 验证范围仍待核对 |
| R5 | [空目标演练](../../tests/v9_empty_indexes.py)先销毁源容器，再按合成备份重建 Qdrant、Elasticsearch、MySQL 图边、MinIO 和 SpiceDB | 单机演练，未验真实异地备份传输、凭据、全站失效和恢复目标 |
| R6 | [离线复算](../../scripts/v9_evaluation.py)隔离调试与盲测来源，按风险和版本复算文档与证据召回、引用、关键事实和拒答。关键题退化阻断 | 待企业原件、独立盲标与正式双版本对照 |
| R7 | 同一工具逐请求统计延迟、排队、双向连续追平、冻结、资源和账单。实测本机固定向量三轮，每轮 50 次 | 缺追平、冻结、峰值与账单，容量校验按预期失败。未确定目标吞吐、硬件成本或真实模型负载上限 |
| R8 | 按 13 组工作包与环境组合、候选版本、文件摘要、有效期和三名不同复核人检查缺口 | 外部登记和签认尚未取得。工具不能自行证明登记来源，齐备也只允许送审 |

## GPT 实测范围

使用平台 `941b4a4` 的独立副本。先运行 `deploy/calibrate-judge.py --allow-paid-synthetic`，5 个正确答案都接受，5 个错误答案都拒绝，1,612 Token。随后仅在临时副本中将 `VerifiedCitationStreamV9Test` 的选择器接到受限代理，用“七天内可退。定制品除外。”验证定制品问题的逐句引用、校验和流结束，1 次请求 166 Token。两项共 11 次，1,778 Token，模型为 `gpt-4o-mini-2024-07-18`。未发送企业原件。临时测试补丁留在本机，常规 CI 不调用付费接口。

## 复核入口

在 Ai-Infra 根目录运行。使用 Python 3.12 或更新版本，历史工具沿用[技能环境](../AGENT_SKILLS.md)。平台和授权仓库的路径可通过 `PLATFORM` 与 `V9_AUTH_ROOT` 指定。五组件演练需要 Docker Desktop 的 desktop-linux 上下文和本地镜像。

```bash
python3 -B tests/v9_readiness.py
.local/skill-tools/bin/python -B tests/v9_history.py
python3 -B tests/v9_operations.py
python3 -B tests/v9_evaluation.py
python3 -B tests/v9_empty_indexes.py --full

P=../LLM/langchain4j-platform
python3 -B scripts/v9_readiness.py components "$P"/knowledge-service/target/*-SNAPSHOT.jar "$P"/database-migrations/target/*-exec.jar 1.19.2
python3 -B scripts/v9_readiness.py execution .local/v9-drills/f0a71c0-execution.json
python3 -B scripts/v9_readiness.py drill .local/v9-drills/f0a71c0

T=$(mktemp -d)
python3 -B tests/v9_evaluation.py --example "$T/example"
python3 -B scripts/v9_evaluation.py quality "$T/example/quality-plan.json" "$T/example/quality-rows.json"
python3 -B tests/v9_evaluation.py --measure "$T/measure"
# 以下命令在缺少完整观测时应退出 1
python3 -B scripts/v9_evaluation.py capacity "$T/measure/capacity-plan.json" "$T/measure/capacity-rows.json"
```

本地快照不入库。其他机器按[隔离复验步骤](../chunking-v9/READINESS_PLAN.md#验证与交接)生成独立批次，传入对应目录。R2 单独运行平台 `ExecutionIdentityV9Test` 后读取 `knowledge-service/target/v9-execution.json`，不拼入第 6 版索引。

### 受控输入

- R1 用 `.local/skill-tools/bin/python -B scripts/v9_history.py registry.json observations.json --registry-sha256 "$PIN"`。登记和观测格式见[测试样本](../../tests/v9_history.py)。PIN 由独立保管方提供，对登记原始字节取 SHA-256。观测携带相同的 registryDigest 和 cutoff，按登记顺序从 1 标号。不可用的访问检查不能记成拒绝。
- R8 用 `python3 -B scripts/v9_readiness.py review candidate.json register.json evidence --registry-sha256 "$PIN"`。此处 PIN 对应独立运行登记原始字节。候选摘要按 Python JSON 排序键、紧凑分隔符编码。证据目录按原始字节摘要命名为 `<sha256>.json`。完整样例见[复核测试](../../tests/v9_readiness.py)。拒绝把同一程序生成的测试签认作为真实审批。
- 上述只读命令退出 0 表示对应输入检查通过，1 表示发现缺口，2 表示无法有效复核。任何返回码都不触发部署、迁移、切流或清理。

## 第十六批复验记录

本轮 Ai-Infra 代码截至 `c208622`，平台 `f0a71c0`，授权服务检出 `105d15e`，未修改授权仓库。以下各项分别运行。不能把几个环境的通过数相加作为一次生产验收。

- **平台回归**　25 个模块共 2,100 项，2,040 通过，60 项条件跳过，无失败或错误。另测 MySQL 8.4 两种排序规则从 V10 升级到 V15，执行身份在 H2 和 MySQL 各通过 5 项。对照调岗、部门不变但成员版本变更、租约被抢、向量写后撤权、授权关系写后调岗。最后一种保留已写事实并转人工对账。两端独立复核合成回执，未将组织替身当成真实身份。
- **默认路径**　从同一平台提交另行打包，`scripts/test-business-stack test` 临时栈 8 个探针均返回 200，14 个场景通过，12 次调用、8 个任务，未送达 0。
- **空目标恢复**　8 条写入、3 个墓碑，共同水位 107。五个源容器均已停止，全新目标无实例复用。分别注入过期 ES 文档、缺图边、对象损坏和撤权复活，均阻止恢复读取。修复后纪元 15、读栅栏 9，两路只命中 d1/v3。源停止后至首次完整正确响应 41,350 毫秒，含故障注入，不能作为异地 RTO。
- **制品**　知识服务 SHA-256 为 `db02eac4afdc613a209c9ac5b0f02bf7305fc80dad45f8ae28fb3c3fe5771368`，gRPC 1.75.0、protobuf-java 3.25.8、elasticsearch-java 8.13.4、Connector/J 26.10.0。迁移器为 `72f37a973f7ec0675db4367b961a33d0e35e12e1c5d25ef1916a87b121fcf183`，Flyway core/mysql 11.14.1、Connector/J 8.4.0。两个驱动分别验收。MySQL 8.4 超出当前 Flyway 报告的最高已验证版本 8.1，保留告警。
- **环境**　本机忽略目录 `.local/v9-drills/f0a71c0-baseline/` 保留复核用制品摘要、测试驱动、用量、向量观测与镜像 ID。images 按 MySQL 8.4、Qdrant 1.19.2、Elasticsearch 8.15.3 smartcn、SpiceDB 1.56.2、Redis 7 alpine、MinIO latest 排列。并行时两次在 Elasticsearch 就绪检查返回 curl 52，最终隔离副本只将该检查重试上限从 30 增到 180，断言不变。
- **最终隔离全集**　平台 `f0a71c0` 使用全新空库完成 V15 迁移、物理往返、冷恢复和会话校验。258 项全部通过，无跳过。第 6 版索引 24 组导出，F01–F14 共 100 条映射。原目录与归档两次复核的批次摘要均为 `f1201c5af564e9bebc674aed73163568aa3cc5678f543c0598f29e2117205044`。独立的执行身份文件单独校验。
- **Ai-Infra**　完整 `scripts/ci` 通过。新增 35 项离线测试，复核 6 项、历史 7 项、操作与恢复 12 项、质量与容量 10 项。原有技能测试 20 项通过。
