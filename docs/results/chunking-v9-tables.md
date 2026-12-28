# Chunking v9 第三批表格复验

2026-12-28。对应 [V9-03](../chunking-v9/IMPLEMENTATION.md#v9-03-表区与业务键) 和[固定报价反例](../chunking-v9/KEYS.md#4-固定反例)。[平台 dd5c0b7](https://github.com/lirji/langchain4j-platform/tree/dd5c0b7aa94ddf39c36cd350b5f753c3b9e6ac3d/knowledge-service) 与 [Ai-Infra d99a9c1](https://github.com/lirji/ai-infra/blob/d99a9c1/tests/chunking_v9_tables.py) 使用独立标注。生产仍使用 v8，未连接真实企业数据、模型或授权服务。

## 已验证的调用方式

受信代码按分区、导入类型创建不可变的 `TablePolicy`，用 `Binding` 指定原件块号（从 0 开始）、工作表名（无工作表用空串）、表头深度（0 至 4）及可选模板。模板按物理列顺序列出完整标题路径，单位保留在标题中。模板的 `Key.column` 从 1 开始，输出 `BusinessKeyPlan.columns` 沿用从 0 开始的下标。键格式限原样值和严格的 YYYY-MM。模板声明键最多 8 列。

1. 将策略摘要 `policy.digest()` 放入 `GenerationSpec.Artifacts.templates`，用实际切片工厂和解析配置生成规格。切换分区、导入类型、模板版本、路径、列次序或降级规则都会改变摘要。
2. `policy.inspect(ledger, checkpoint)` 只观察判定。它返回含原文的内存表区，禁止直接记录或公开。受控规划使用 `factory.planTables(preview, policy, spec, work)`。该入口核对摘要和切片设置，拒绝工作表错配、模板复核和失效绑定。
3. 从 `EvidencePlan.tableKeys()` 读取最终装箱结果。观察时可通过的长键仍可能在实测装箱时超限。强制模板阻断，允许定位的表统一改用物理行号，原键作为普通字段完整切片。没有可信表头的块保留第一行。可降级模板结构漂移时也保留第一行。

XLSX 固定样本实际经过 POI、隔离进程和父进程复验。前四行内的合并范围只传播已验证的表头锚点，原值不复制到空格。计算字段、隐藏内容告警所在工作表保守停用自动键。合并锚点、行键及原值范围分别回指账本，检索文本中的路径分隔符不进入证据。旧的显式列号入口仍可用于旧样本，不具备模板约束。

## 独立标注结果

| 输入 | 判定 | 字段数 | 实际片数 |
| --- | --- | ---: | ---: |
| 24 行笛卡尔积，单价逐行唯一 | 推断物料编码、工厂、供应商、生效日期 | 48 | 48 |
| 三行报价，带必选模板 | 按声明保留全部四列 | 6 | 11 |
| 相同三行，无模板 | 物理定位 | 18 | 19 |
| 重复报价改价，无模板 | 物理定位 | 150 | 150 |
| 缺失生效日期，无模板 | 物理定位 | 144 | 144 |
| 重复或缺失，分别使用必选模板 | 两份都阻断复核 | 0 | 0 |

7 组中推断 1、声明 1、定位 3、复核 2。采用业务键的两组均与标注一致，误选 0/2。366 个预期非键字段（定位模式含所有列）覆盖 366/366，372 片均匹配行、表头来源及连续 UTF-16 区间，空值保留位置。重复上下文不增加字段计数。测试另注入错行、遗失合并锚点、区间缺口、缩短键、复核时泄漏切片五种错误，均须拒绝。结果仅描述上述构造样本。

## 复验

在 Ai-Infra 根目录执行，环境沿用[第二批](chunking-v9-evidence.md#本地复验)。

```bash
set -eu
platform=../LLM/langchain4j-platform
(cd "$platform" && bash deploy/test-chunking-v9.sh --with-objects)
python3 -B tests/chunking_v9_tables.py "$platform/knowledge-service/target/v9-table-results.json"
python3 -B tests/chunking_v9.py "$platform/knowledge-service/target/v9-synthetic-selection.json"
```

专项共 79 项通过，无跳过。Ai-Infra 的 `scripts/ci` 无参数运行表格评测，使用独立构造的未拆片基准检查校验器；跨仓复验须显式传入本轮生成的 JSON，不能把基准片数当作 Java 装箱结果。

## 未完成范围

- 输入仍以单个矩形表块为边界。未自动拆分同一工作表内的多张表，不规则宽度会拒绝规划。多级路径依赖服务端确认深度，未加入标题、币种行或跨页重复表头自动消解。
- 只对字典内单一明确主体及已识别必要维度作全表验证，未扩展到自由组合搜索。单位仅按完整表头匹配，不作币种或数值转换。尚未接入模板持久化、审批及在线任务授权。
- [V9-04 和 V9-05](../chunking-v9/TABLES.md) 仍需补齐 PDF 坐标、OCR 证据、跨页表和断行还原。本次未改在线检索、会话、代次发布或迁移保护。
