# Chunking v9 第五批 PDF 网格和无重印表头复验

2026-12-28。[平台 344e033](https://github.com/lirji/langchain4j-platform/tree/344e03392f0e3e06d9acb2efd07109919958b141/knowledge-service) 与 [独立评测 45d610c](https://github.com/lirji/ai-infra/blob/45d610c/tests/chunking_v9_grid.py)。接续[第四批](chunking-v9-boundaries.md)，覆盖 V9-04、05、06 的部分场景。生产路径继续使用 v8。

## 表格识别

- 有框原生 PDF 使用 PDFBox 获取水平和竖直描边。先按裁剪页归一化，再按线段相交关系分组。校验横纵分隔线是否完整覆盖整个网格，允许单条长线、逐格画矩形及相接的分段实线。词框必须完整落入一个格子，价格右对齐不影响归列。
- 一个格子可以含多个词。词间原文只能有空白，证据区间直接取自原页。遇到其他格子的内容穿插、重叠或倒序时拒绝合并。无框表仅对可确认的 Description、Name、名称、描述、说明、备注列尝试相邻词合并，其他列仍要匹配表头锚点。
- 单页保留至多 1024 条候选轴向线段、32 个网格，每个网格至多 256 列、8192 个格子。原件账本新增可选 grids 字段。子进程与主进程复核坐标、页块和结构预算。断边、虚线、裁剪不明或超限可触发 PDF_GRID_UNCERTAIN。空格、文字压线或无法归列时保留原页。未经验证的 OCR 和旋转页不进入该识别路径。

## 无重印表头的续表

由受信平台代码配置页段，禁止上传方用正文自行指定模板。块号从 0 开始，首尾均包含。下例对应第 1 至 3 页的表 7。

```java
var quote = new TablePolicy.PdfSeries(0, 2, "quote", 1, 7,
        List.of("No", "Description", "Price(USD)"));
var policy = new TablePolicy("org", "native", List.of(), List.of(quote));
var tables = PdfTables.inspect(preview.ledger(), policy, work::localCheckpoint);
```

使用 policy.digest() 设置 GenerationSpec.Artifacts.templates，再调用 DocumentSplitterFactory.planTables。摘要版本为 table-policy/3，包含 pdf-series/1、模板 ID、版本、表号、页段与完整列名。旧规格必须重新生成。未提供绑定时，预览不会推断后两页缺少的表头。

每个绑定页需要同一张完整网格。首页必须有明确表号和匹配的列名与单位，后页须有同号续表标记，如 Table 7 (continued) 或续表 7。续页不重印列名，行号必须连续。每条边都要核对相邻页与首页，列边界相对表宽的偏差不超过 2%，行号列起点差不超过页宽的 2%，页边距离不超过 15%。绑定页段重叠、缺页、换表号、单位不匹配、累计漂移、行号跳变或片长不足都不能交付半条链。

## 复验结果

| 输入 | 结果 |
| --- | --- |
| 非零裁剪原点，整线和逐格矩形 | 两种文件都识别出 2 行报价、2 段表外正文。blue valve 与 125.00 同行，red valve 不带上一行价格 |
| 无框、多词描述 | 原先退回整页的样本已按行切出，描述的原始空格和来源区间一致 |
| 断线、虚线、1025 条重复线、价格压线 | 不提交猜测网格，测试保留原页文本 |
| 3 页合成 PDF，仅首页有表头 | 5 行报价，2 个边界均为 100 分。最后一行有 3 个首页表头范围和 4 个末页范围，覆盖续表标记、行号、描述和价格 |
| 内存证据归档读回 | 7 个来源可整组读回，限额为 6 时整组排除。独立评测注入错页、币种替换、错表号、漏词、邻行、价格替换和偏移错误，7 种均未命中 |

专项共 102 项通过，无跳过。新样本使用真实 PDFBox 文件及隔离解析进程，内容为固定合成数据。此处的 100 分代表规则满足程度，不是企业文档识别率。

## 本地复验

环境沿用[第二批](chunking-v9-evidence.md#本地复验)。在 Ai-Infra 根目录执行。

```bash
set -eu
platform=../LLM/langchain4j-platform
(cd "$platform" && bash deploy/test-chunking-v9.sh --with-objects)
out="$platform/knowledge-service/target"
python3 -B tests/chunking_v9_grid.py "$out/v9-grid-selection.json"
python3 -B tests/chunking_v9_pdf.py "$out/v9-pdf-selection.json"
python3 -B tests/chunking_v9_tables.py "$out/v9-table-results.json"
python3 -B tests/chunking_v9.py "$out/v9-synthetic-selection.json"
```

scripts/ci 无参数运行各独立校验器。跨仓联验必须传入本轮导出的合成 JSON。

## 剩余边界

绑定页段当前限单网格、2 至 31 列和显式行号，首页至少两条记录，续页可只有一条。任意标题、嵌套合并格、同页多个无表头续表、无框无表头、非连续来源的跨行文字及扫描件仍需专门验证。未接入模板持久化与审批、在线入库、会话引用或生产索引迁移。
