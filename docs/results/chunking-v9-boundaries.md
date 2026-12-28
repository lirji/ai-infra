# Chunking v9 第四批表区和跨页复验

2026-12-28。[平台 084e0f9](https://github.com/lirji/langchain4j-platform/tree/084e0f918364cdded77facbe7806e932395da483/knowledge-service) 与 [独立评测 5b61845](https://github.com/lirji/ai-infra/blob/5b61845/tests/chunking_v9_pdf.py)。对应 [V9-03 至 V9-06](../chunking-v9/IMPLEMENTATION.md)。本次使用合成材料和隔离组件，生产继续使用 v8。

## 入口和兼容性

- 通过 `ChunkingPreview.inspect` 解析工作簿。新表区各有块号，绑定前从预览核对块号、工作表名和物理行号。原始表格行号从 1 开始，空白分隔行不产生业务记录，前后记录不重新编号。
- `preview.pdfTables(checkpoint)` 返回表区、边界决定和超限块。表区内有页号、栏、归一化列边界、表头、行号和来源框。只需兼容旧页级判断时仍可用 `links()`。
- 使用 `DocumentSplitterFactory.planTables` 生成证据。纯 PDF 也传入受信来源创建的 TablePolicy，绑定列表为空。策略摘要的版本前缀从 table-policy/1 变为 table-policy/2，须以新摘要生成规格。原有显式列号入口和 v8 在线路径不启用新 PDF 装箱。
- 新规划先核对整份候选的字素、来源、片长和预算，再按行生成 pdf-row。pdf-description 包含两页完整的物理行和表头。表外非空正文按原区间保留为 pdf-prose。若识别超限、任一行装不下或存在跨页条款依赖，放弃本次表格替换，沿用原页规划。最终覆盖检查仍会拒绝丢失正文的结果。

## 验证结果

| 场景 | 检查结果 |
| --- | --- |
| 同一 XLSX 中的订单和物料 | 实际 POI 文件经独立进程读取，显式空行和未写入空行的结果相同。分为两表，后一表从第 6 行开始，合并锚点属于第二块，第 9 行保留北京与甲。两表使用各自键列 |
| 隐藏、公式、稀疏列 | 存在隐藏行列时不自动分区。工作表公式告警约束全部子表。参差行按实际存在的列定位，缺列不补值，强制模板复核。未确认的两行间隔不能沿用首表模板 |
| 双栏原生 PDF | PDFBox 合成两页，每页两栏。独立进程解析后识别 4 个局部网格、2 条同栏关联，均为 80 分。8 行报价独立切片，另保留 2 段表外正文，未混合左右栏价格 |
| 描述续写 | 固定词框构造两页，17 号记录在两页重复，SKU 相同且两侧均有标记。85 分关联，4 个物理行形成 3 组。内存归档回读第 17 号记录的 12 个范围，预算仅允许 11 个时整组排除 |
| 否决和复核 | 同号异键、缺一侧标记、续写含数字均保持独立并复核。新章节和空页阻断。列宽漂移超限拒接，33 张候选表触发整页降级。单价单位冲突、并列候选和三页漂移沿用既有规则测试 |
| 独立标注 | 按固定的原始两页分别计算区间。篡改页码、删键、错偏移、颠倒顺序、替换行号、漏续写段均未命中。另复验第三批 7 组报价和第二批逐句证据 |

专项合计 94 项，无失败和跳过。Redis 和 MinIO 由专项脚本创建临时实例。跨页描述使用内存对象库验证归档协议，双栏 PDF 与断行是两组不同的样本。未直接测量企业原件识别率。

## 复验命令

环境沿用[第二批](chunking-v9-evidence.md#本地复验)，在 Ai-Infra 根目录执行。

```bash
set -eu
platform=../LLM/langchain4j-platform
(cd "$platform" && bash deploy/test-chunking-v9.sh --with-objects)
out="$platform/knowledge-service/target"
python3 -B tests/chunking_v9_pdf.py "$out/v9-pdf-selection.json"
python3 -B tests/chunking_v9_tables.py "$out/v9-table-results.json"
python3 -B tests/chunking_v9.py "$out/v9-synthetic-selection.json"
```

Ai-Infra 的 scripts/ci 无参数运行校验器，使用独立构造的样本。上面三个命令传入本轮 Java 真实导出，才能证明两仓契约一致。

## 适用边界

1. 工作表按纵向物理间隔至少两行、已知主体和配套列、后续数据共同判断。支持部分中文单层表头及“物料 / 编码”二级表头。未覆盖左右并排 Excel 表、通用标题和币种行、倒置表及任意层级自动推断。
2. 原生 PDF 当前要求水平、表头带显式行号列、至少两行连续记录、单格单词框、列起点稳定。多栏依赖同行重印的行号列。未实现边框交点重建、单元格内多词聚合、无重印表头自动识别或扫描件自动续表。OCR 和混合层继续保留原页，不签发精确引用。
3. 自动恢复仅适用于三列的行号、受控标识列和描述列，要求同号同键、下页续与接上页或 [more] 与 [continued] 成对、描述无数字。保留标记与两份来源，不补首列，不拼接金额。其他模式和真实模板全链复核仍待补充。
4. 本轮未接入正式模板审批、线上入库与查询链路，未迁移存量索引或变更权限。后续依照[实施清单](../chunking-v9/IMPLEMENTATION.md)继续。
