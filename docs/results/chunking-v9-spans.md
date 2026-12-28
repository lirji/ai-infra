# Chunking v9 第六批 PDF 合并格与多段引用复验

2026-12-28。[平台 c0a26ff](https://github.com/lirji/langchain4j-platform/tree/c0a26ff8462c174da6a0d3ceeb0318c71bf5364a/knowledge-service) 与[独立评测 958095e](https://github.com/lirji/ai-infra/blob/958095e/tests/chunking_v9_spans.py)。接续[第五批](chunking-v9-grids.md)。仅覆盖有框原生 PDF 的部分场景。生产仍用 v8。

## 如何避免把价格拼进描述

PDFBox 生成的报价页按原文顺序读出 `1 Valve Blue 125.00`，下一行才出现 `stainless steel`。切片将描述显示为 `Blue stainless steel`，归档保留两段独立原文，价格 125.00 只属于价格列。第二条报价为 Red，价格 90.00。两条报价都引用第 3 行第 2 列的 Valve，避免给第 4 行虚构一个类别来源。

- 网格内部采用从零开始、左闭右开的矩形。逐段检查边线，仅在内部边线完全消失且外框闭合时恢复合并关系。表头深度由首列行号格确定，上限四层。展示时用 ` / ` 连接路径，例为 `Offer / Price(USD)`。同组共用的上层表头只引用一次。
- 仅 Category、Group、类别、分组、工厂允许纵向共享标签。多段文本限于 Description、Name、描述、说明、备注、名称。归档表号、行列从 1 开始，按原页物理位置定位。跨页继承的表头仍指向首页。表题和普通正文不附加单元格坐标。
- 合并金额、同格冲突类别、价格拆行、L 形缺边和嵌套网格样例退回原页。越界、相互重叠或退化为单格的合并范围在账本构造时拒绝。策略摘要升至 `table-policy/4`，重建规格时应重新计算模板摘要，禁止沿用旧摘要冒充新规则。

## 验证

从 Ai-Infra 根目录执行。需要相邻平台仓库、JDK 21、Maven 和容器运行环境。专项使用独立 Redis 和 MinIO。跨库核对需显式传入平台导出文件，单独运行 Ai-Infra CI 只验证本地样例与评分逻辑。

```bash
set -eu
platform=../LLM/langchain4j-platform
out="$platform/knowledge-service/target"
(cd "$platform" && bash deploy/test-chunking-v9.sh --with-objects)
python3 -B tests/chunking_v9_spans.py "$out/v9-spans-selection.json"
python3 -B tests/chunking_v9_grid.py "$out/v9-grid-selection.json"
python3 -B tests/chunking_v9_pdf.py "$out/v9-pdf-selection.json"
python3 -B tests/chunking_v9_tables.py "$out/v9-table-results.json"
python3 -B tests/chunking_v9.py "$out/v9-synthetic-selection.json"
(cd "$platform" && mvn -B -pl knowledge-service -am test)
bash scripts/ci
```

v9 专项 106 项全部通过，含独立 Redis 和 MinIO 回归。五组跨库导出均通过独立核对。知识服务及依赖模块另跑 923 项，跳过 25 项，失败和错误均为零。两轮有重合，不合并计数。

两组分别有 10 和 9 个引用范围。将上限设为 9 时第一组整体舍弃。独立评测逐项修改共享锚点、价格、描述尾段、列号、表号、重复表头及跨价格的连续区间，七种错误都使受影响的组无法命中。

## 尚待验证

尚无企业原件、扫描件识别质量或线上召回数据。嵌套表的结构化提取、无框且无重印表头的续表、模板审批与任务绑定、在线权限校验与流式引用、索引迁移与回滚演练仍需继续。未切换生产索引。
