# Chunking v9 第七批模板审批与任务绑定复验

2026-12-28。接续[第六批](chunking-v9-spans.md)。[平台实现](https://github.com/lirji/langchain4j-platform/tree/f7c30ca52f6792df90a1a200c45b4bd6ee1d72b1/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation)与[独立评测](https://github.com/lirji/ai-infra/blob/b74d012/tests/chunking_v9_templates.py)。本批只交付 v9 受控准备入口，生产仍走 v8。

## 版本与审批

1. 平台授权端口按分区、导入类型和动作返回唯一主体。提交、读取、审核、撤销、解析分别鉴权。提交人不能审批自己的版本。每份定义可包含工作表绑定或 PDF 页段，要求二选一，最多 500 项，序列化提交记录最多 60,000 个 Java 字符。
2. 分区目录复用 CatalogStore。按导入类型从 1 连续编号。提交、审批、撤销均保留主体和时间。提交内容不可覆盖。审批明确核对提交时的策略摘要，通过与驳回竞争时只保留一个结果。若写入后应答丢失，重读原有版本和决定，不生成第二条决定。
3. 目录修订号与模板内部修订号分开。策略摘要由 table-policy/4 根据模板内容、分区和导入类型计算。审批通过时创建摘要到版本的唯一索引。新模板获批不会切换正在使用的代次。撤销保留历史并禁用该摘要。恢复需提交具有新策略摘要的定义并按代次流程启用。
4. 任务绑定在同一次 Redis 条件写入里检查审批、撤销标记、路由快照和任务键。撤销前读出的条件不能在撤销后创建新绑定。一个任务只允许一份绑定，重试需要匹配原件身份、模板、代次、纪元、停读版本和规格摘要。

## 解析入口与失败行为

服务端先为一个分区注入目录、任务仓、原件仓、授权端口、切片器、解析限制与代次制品。调用顺序如下。

```java
var pin = worker.bind(jobId);
var plan = worker.prepare(pin, work);
```

- bind 根据任务 ID 重新读取权威任务。JobAccess 负责文档和任务授权并返回可信导入类型。请求不能直接传入模板或来源。测试将任务分类设为 untrusted，授权端口返回 orders。缺失权限、错误租户、导入类型漂移、已终止任务或规格不一致时拒绝处理。
- OPEN 允许新绑定。DRAINING 只允许已绑定且未停读的任务继续。FROZEN 与 SUSPENDED 拒绝准备。停读后在同一代恢复也会改变 readFence，旧绑定失效，需新任务。
- prepare 从原件仓打开输入流，通过隔离进程解析，按实际读取的原文重算 SHA-256。解析前、解析后和返回前复核任务身份、权限、模板和路由。工作预算负责租约和取消检查。解析时撤权会阻止后续切片。错误不自动改选其他模板。
- 测试用 CSV 含 001 和 002 两条报价。第 1 版绑定成功后批准第 3 版，已有任务继续使用第 1 版。首列仍为声明键。改变原件末位数字、保留原引用时，准备失败。

## 复现

从 Ai-Infra 根目录执行，依赖 JDK 21、Maven、Docker、本机 Redis 与 MinIO 镜像。专项脚本只重启本次创建的 Redis 容器。

```bash
set -eu
platform=../LLM/langchain4j-platform
out="$platform/knowledge-service/target"
(cd "$platform" && bash deploy/test-chunking-v9.sh --with-objects)
python3 -B tests/chunking_v9_templates.py "$out/v9-template-pin.json"
python3 -B tests/chunking_v9_spans.py "$out/v9-spans-selection.json"
python3 -B tests/chunking_v9_grid.py "$out/v9-grid-selection.json"
python3 -B tests/chunking_v9_pdf.py "$out/v9-pdf-selection.json"
python3 -B tests/chunking_v9_tables.py "$out/v9-table-results.json"
python3 -B tests/chunking_v9.py "$out/v9-synthetic-selection.json"
(cd "$platform" && mvn -B -pl knowledge-service -am test)
bash scripts/ci
```

专项 109 项均通过，无跳过。独立 Redis 开启 AOF 和每次写入同步，重启容器后比较整个测试分区的目录字段，审批、撤销、任务绑定及回执均一致。另用内存目录模拟写入成功后丢失响应，重试取回原决定。独立 MinIO 联验沿用既有证据归档用例。另跑知识服务及依赖模块 926 项，跳过 26 项，失败与错误均为零。两轮有重叠。

六组跨库导出均通过。Ai-Infra 的 scripts/ci 单独使用固定合成样例。传入平台导出文件后才会跨库核对。Python 重算原件引用、模板、向量空间与代次指纹，并固定完整策略与解析参数。覆盖 12 种错误，包括替换租户、原件、版本、审批人、撤销状态、主键和处理参数。

## 上线前仍需完成

- 当前测试使用内存任务仓和原件仓，复用正式接口。模板目录使用隔离 Redis。授权端口由测试实现，尚未接入真实 IAM、在线管理 API 和正式入库工作进程。模板撤销对已发布索引的影响需单独处理。
- 当前按一个任务租户对应一个目录分区验证。多级分区映射、跨库事务恢复、任务回执清理与容量告警仍待完成。受控准备只返回 EvidencePlan，正式发布需要再次原子核实准入资格。
- 下一步联验在线检索与流式引用中的撤权及停读，再做真实索引迁移和回滚演练。没有使用企业原件或调用付费模型。
