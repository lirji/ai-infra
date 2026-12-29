# Chunking v9 第十七批实施与联验

2026-12-29 · [实施方案](../chunking-v9/ACCEPTANCE_PLAN.md) · [详细设计和 16 个验收用例](../chunking-v9/ACCEPTANCE_DESIGN.md#验收用例) · [实施清单](../chunking-v9/IMPLEMENTATION.md#v9-18-真实资源验收)

**默认 v8，v9 生产 HOLD。** 已复现向量写后调岗、失租和第二个 worker 接管。任务保留原准备快照并转入人工复核。物理向量仍存在。另一组在授权写后调岗，未登记的文档仍保留可读关系，须阻断发布。没有接入企业资料、真实组织或目标硬件，没有替换常驻栈。

## 跨仓实测

[授权仓 48bbdc1](https://github.com/lirji/auth-platform/commit/48bbdc127e2ec00fba5fd75e2d024f6198c1d5a5)在临时 PostgreSQL 上应用 V37，通过 Tomcat 提供意图、绑定和执行决定。[平台 fc8fb6e](https://github.com/lirji/langchain4j-platform/commit/fc8fb6e09d6150453cdc32e6411d59db74f294a4)由 Netty 网关测试取得意图，知识服务测试再提交任务。两个测试进程通过临时文件传递票据，真实授权请求走回环 HTTP。JDBC 任务库用 H2，组织投影与登录身份为合成数据。两个 worker 之间通过过期租约查询和修订条件接管。

| 观测 | 对照文档 | 调岗文档 |
| --- | --- | --- |
| 写入顺序 | 向量、授权、登记 | 仅向量，写后由 sales 调到 Sales |
| 最终状态 | READY | MANUAL_REVIEW，错误 EXECUTION_DENIED |
| Qdrant 原始近邻查询 | 一条 | 一条 |
| SpiceDB 强一致 view | 所有者和同部门成员允许，第三个测试主体拒绝 | 三个样例全部拒绝 |
| 内存登记读回 | 存在 | 不存在 |

**关系写后调岗仍有残留。** [平台 6355087](https://github.com/lirji/langchain4j-platform/commit/6355087b7a434f2f34ea3bed407276591475f591)将调岗点移到关系写入成功、当前 worker 后置复核之前。这组不注入失租。任务进入 `MANUAL_REVIEW / EXECUTION_RECONCILE`，准备快照保留，普通重试抛出冲突且任务修订不变。内存登记没有该文档。全量流式读回确认该文档仍有 owner、home_dept、parent_space 三条关系。强一致权限检查中，所有者和旧部门测试成员仍可通过 view，第三个测试主体被拒。该结果说明阻止登记和重试无法撤销已写关系。尚未证明可经正式入口读到正文。

下一步先把文档版本与当前发布状态加入读侧校验，未登记或未决版本在检索、下载、分享及缓存路径一律不可用。写侧需保存关系操作回执与版本前置条件。修复时只处理能证明属于本次操作的增量，存在合法并发授权时转人工，禁止按文档整组删除。复验必须包含旧会话、同键新版本、正常对照和撤权前后查询。

[联调入口](../../tests/v9_organization.py)按提交归档两仓，使用临时目录和随机端口。[物理观察器](../../tests/v9_physical_observer.py)收到 worker 的阶段信号后写入合成向量和固定关系，收到存储确认才允许继续。此测试证明阶段执行和接管结果。生产写入适配器、真实登录、文档级条件写、持久登记、目录投影及外部检索未在这条链上连通。禁止把裸向量存在视为已发布，也不能仅凭权限拒绝推断所有旧入口安全。

## 工作包和缺口

| 设计用例 | 本轮可复验 | 未完成条件 |
| --- | --- | --- |
| R0.1-01 | [基线和分页](../../scripts/v9_integration.py)绑定三仓提交、制品摘要、分区、策略、水位、时效与页次。换授权提交、缺页会失败 | 独立保管方提供可信摘要和实际制品 |
| R1.1-01、02 | [历史核对](../../scripts/v9_history_import.py)合并登记、任务、成员区间、直接关系、访问观测。核对初始归属、后续编辑、删除与撤权，冲突输出行号和原因。合成示例 1 篇、1 个任务、3 条成员、4 条关系、6 次访问，无孤项 | 未拉取生产数据，未改权。需核对原始源导出完整性及历史全量 |
| R1.2-01 | 核验搜索、下载、分享、旧入口、缓存、会话、重试、同步、发布九条观测。均要求正常对照可达，目标拒绝、零字节、零写入且隔离版本递增 | 核验器不执行封禁。需逐入口实测 |
| R2.1-01、02 | 新增知识应用专用授权，在线上传、审核发布和重试校验主体、目标、作用域和组织版本。独立 HTTP 探针以 8 线程分别请求意图、绑定各 24 次，同键回执一致 | 真实组织源缺序和同步时限、机器身份、跨服务响应丢失仍待验证。授权端未独立读平台租约 |
| R2.2-01 至 04 | 绑定后提交，在接管时重新判定，覆盖上表的调岗点。强制模式限制兼容路径 | 关系写后仍有残留，待补条件写与撤权竞态、预留核销、目录断连、审核人替换和同步源停用。保留默认关闭 |
| R3.1-01、02 | [平台 5d7c8c1](https://github.com/lirji/langchain4j-platform/commit/5d7c8c1cd64a771c3c67f3fec99079d5f91d7119)隔离管理面支持 preview 和 result。回执返回 MATCH、MISMATCH 或 UNKNOWN。离线检查审批撤回、事件顺序、回执、保留期及提交次数 | submit 关闭。未对接真实审批、独立不可改写归档或只恢复读的执行端。缺回执不重放 |
| R6.1-01、R6.2-01、02 | [标注导入](../../scripts/v9_annotation_import.py)校验同源分组、账号别名、关键题双人及分歧裁决，拆分评分真值和运行清单。合成有答案、无答案、拒绝三题成对复算通过。[预算预留](../../scripts/v9_annotation_budget.py)测试并发、超时未结算和版本漂移 | 未完成企业独立盲测。SQLite 为单机测试账，未接分布式计费或真实请求链 |
| R8.1-01 | 原有 13 个范围和三方签认基础上，校验独立登记、输入、逐例结果、必测编号和归档。计划与观测同时漏项也拒绝 | 依赖可信登记方。通用用例检验预先冻结的期望与观测相等，不能独立证明来源真实。通过最多送审 |
| R4、R5、R7 | 保留[第十六批](chunking-v9-readiness.md)证据的原有范围 | 目标版本矩阵、完整异地恢复和目标容量仍未验收 |

## 复验方法

在 Ai-Infra 根目录运行。需要[本地技能依赖](../AGENT_SKILLS.md)。前三组共 34 项测试已加入 [CI](../../scripts/ci)。最后两条另需两仓 Git 对象、Java 21、Maven 本机缓存和 Docker Desktop 预置镜像，不属于常规 CI。

```bash
.local/skill-tools/bin/python -B tests/v9_history_import.py
python3 -B tests/v9_integration.py
python3 -B tests/v9_annotation_import.py
python3 -B tests/v9_organization.py 48bbdc1 6355087
python3 -B tests/v9_organization.py 48bbdc1 6355087 --after-relation
```

以下命令只生成合成输入。正式核对必须使用独立渠道给出的摘要。评分计划和原始标注留在受控区，仅向运行方提供 `runner.json`。

```bash
set -eu
T=$(mktemp -d)
PY=.local/skill-tools/bin/python
PIN=$("$PY" -B tests/v9_history_import.py --example "$T/history")
"$PY" -B scripts/v9_history_import.py "$T/history/manifest.json" "$T/history" --manifest-sha256 "$PIN"
python3 -B tests/v9_annotation_import.py --example "$T/in"
PIN=$(shasum -a 256 "$T/in/registry.json" | cut -d' ' -f1)
python3 -B scripts/v9_annotation_import.py "$T/in/registry.json" "$T/in/batch.json" --pin "$PIN" --freeze "$T/out"
python3 -B scripts/v9_annotation_import.py "$T/in/registry.json" "$T/in/batch.json" --pin "$PIN" --compare "$T/in/observations.json"
```

候选复核使用 `python3 -B scripts/v9_integration.py candidate.json independent.json folder --registry-sha256 "$PIN"`。这里的 PIN 专指独立登记原始字节摘要。文件结构见[测试构造器](../../tests/v9_integration.py)。独立登记包含原复核登记和按运行号索引的观测摘要，目录内文件为各自 SHA-256 加 `.json`。历史分页清单中的来源是分页描述，候选基线的来源是对应文件摘要。两种入口分别验证，不能互相替代。

[GPT 引用试验](https://github.com/lirji/langchain4j-platform/commit/6de7cf4)仅发送合成退款条款，实际请求 1 次，返回模型 `gpt-4o-mini-2024-07-18`，共 166 Token。另有四项离线检查。付费命令为平台仓的 `python3 -B deploy/calibrate-judge.py --allow-paid-synthetic --citation`，默认测试不调用。此结果不用于推断企业质量或实际扣款金额。

## 回归与版本边界

- Ai-Infra 本地 `scripts/ci` 通过。新增脚本通过 Ruff 校验，文档命令做了 Bash 语法检查。
- 授权服务本地 334 项通过，单独启动的 HTTP 夹具测试通过。[授权 CI](https://github.com/lirji/auth-platform/actions/runs/52430431069) 通过。
- 平台本地 Maven 25 个模块共 2,104 项，跳过 60 项，无失败。补充安全客户端用例后，网关和安全模块复验 149 项，跳过 6 项，无失败。项目工具集五项检查通过。
- [平台 9fc0169](https://github.com/lirji/langchain4j-platform/commit/9fc016947b089c5d9af83c674bbcfb7f7f874cef)独立归档打包，`scripts/test-business-stack test` 运行临时栈。8 个探针均为 200，14 个场景、12 次调用、8 个任务，未送达 0。该提交较 5d7c8c1 仅新增测试。
- 隔离迁移用平台 5d7c8c1 与授权 48bbdc1，运行平台 `bash deploy/test-v9-migration.sh`。首次并发启动 ES 超时，后续使用 180 次启动重试并先打包授权服务。最终五次 Maven 测试共 261 次执行，零失败、错误或跳过。覆盖 Redis AOF、新 JVM、MinIO 条件写入、合成备份恢复、真实存储与会话端契约。独立复核第 6 版索引的 24 份导出、F01–F14 共 100 条映射及另存的执行证据通过。平台后续至 6355087 只改测试和进度，未将不同批次拼入同一索引。
- 从 9fc0169 成品核对 Qdrant 客户端 1.19.0 和隔离服务 1.19.2。知识服务与迁移器 MySQL 驱动分别为 26.10.0 和 8.4.0，Flyway 11.14.1 提示 MySQL 8.4 超出已验证范围。打包检查无阻断，仍需分开验证两套驱动。
- 本机忽略目录用 `python3 -B scripts/v9_readiness.py drill .local/v9-drills/5d7c8c1` 复核。索引摘要 `fdf052d792655c4d2b0104b422af22a75ff9e547277f595e61b8d2b41a1a976a`，批次摘要 `bac2caf22a0db29f26ae5bcf67a34269560a6e57f8a2953e8d69f53b088b9c85`。另验 `python3 -B scripts/v9_readiness.py execution .local/v9-drills/5d7c8c1-execution.json`。其他机器需从同批合成导出重建。

### 2026-12-29 条件核销复验

使用 Ai-Infra 5eb165a 的隔离观察器，授权仓 48bbdc1、平台仓 a24de00。两条命令均通过，写入目标均为测试新建的临时实例。

```sh
python3 -B tests/v9_organization.py 48bbdc1 a24de00
python3 -B tests/v9_organization.py 48bbdc1 a24de00 --after-relation
```

| 观测时点 | Qdrant 点数 | 未登记文档关系 | 两文档三主体允许 / 拒绝 |
| --- | ---: | ---: | ---: |
| 向量写后调岗 | 2 | 0 | 2 / 4 |
| 关系写后调岗，核销前 | 2 | 3 | 4 / 2 |
| 仅核销本轮新增关系后 | 2 | 0 | 2 / 4 |

临时实例只有一个写者。先查全量关系，要求目标没有旧关系，以不存在前置条件和 CREATE 记录增量。授权写成功后保留返回版本与精确关系。确认 worker 进入人工复核、重试受阻后，核销阶段再比对快照，给三条精确关系逐条附存在条件，同批删除。忽略删除响应，仅从全量关系和逐主体检查确认结果，正常文档和部门成员关系保留。未删除向量，未触碰常驻授权。

正式系统仍须处理并发重授相同关系、租约改变、跨服务断连和未决操作归属。单写者实验无法区分相同关系被其他合法操作重新授予的情况，禁止把本夹具用作线上清理脚本。此处的 view 结果不代表九个读取入口均已联验。
