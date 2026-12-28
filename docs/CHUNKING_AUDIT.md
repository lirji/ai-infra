# 知识库切片调查与对照方法

2026-12-28，关联平台 [15a6068](https://github.com/lirji/langchain4j-platform/tree/15a606820c1d8fcd05e46b53880d7d89985b5661)。本次只读调查 Java 链路。以下短样本直接调用解析器和切分器，未使用 Embedding 或生成模型，不能给出真实召回提升比例。

## 结论

保留统一的预算、权限、版本、来源契约。按解析出的结构选择切片单元，同一个 DOCX 内的正文、代码和表格分别处理。先消除入库错误和来源丢失，再比较是否值得引入语义切分。直接扩大所有分块会增加检索噪音，仍无法合并在上游已分开的短段。

[策略工厂](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/DocumentSplitterFactory.java#L65-L128) 默认 recursive、300 字符、50 重叠，可选 markdown-header、parent-child、semantic 和 Token 预算。实际部署以配置为准。[结构解析](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentParser.java#L46-L80) 把文件拆成块。[切分入口](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentSplitter.java#L29-L75) 逐块调用后续策略，父 ID 加上块号。即使开启父子检索也不能让不同块自然共享一个父段。

## 优先处理的复现

1. **Markdown 代码入库异常**。用 Java 表达式 ```` "```java\n" + "x".repeat(287) + "\n```\n\n# Next" ```` 构造 UTF-8 Markdown，交给 StructuredDocumentParser.parse，再用默认字符预算调用 StructuredDocumentSplitter.split。围栏块包含空行共 301 字符，最后一片全为空白，TextSegment.from 抛出 `text cannot be null or blank`。275 到 295 个 x 的扫描中 287 命中。见[硬切及提交片段](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentSplitter.java#L144-L188)。应回退切点，让尾段带上有效代码。连续空白本身超预算时保留可重建偏移。验收覆盖字符和 Token、CRLF、缩进、连续空行及补充平面字符，确保拼接还原、无空片且不超限。
2. **规则与例外分离**。Markdown 标题、七天内、但定制品除外、管道表格产生四个独立文本块，父子策略仍给出四个不同父 ID。短 DOCX 三段产生三个父块。应在同章节内先聚合短段，保留原段范围，再切子块。例外与其适用条件共用检索上下文，禁止跨文档、版本或权限边界。Markdown 管道表格应走表格解析。
3. **长表格行丢键**。CSV 的 A001 和 840 字说明输出四片，后两片缺少 A001。[当前处理](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/StructuredDocumentSplitter.java#L79-L120) 在宽表分列时保留首列，但单元格再次拆分只重复表头。CSV、TSV、XLS、XLSX 及其他结构表共用此分支。应先扣除表头和稳定业务键的预算，再拆正文。明确复合键和超预算降级，不能把第一列一律视为唯一标识。
4. **TXT 来源过宽**。94 行文本被分为三片，行号均为 1–94。应从原始偏移表计算每片行号，保留重叠区和重复句，不用全文首次匹配反推。

## 分类型的后续验证

| 类型 | 事实与风险 | 候选方案和反例 |
| --- | --- | --- |
| PDF | 两页规则和例外在父子模式仍各自独立 | 匹配续段、续表与重复页眉，保留多页坐标。用页末章节结束和下一页新标题做负例，扫描件另按 OCR 质量分组 |
| 表格 | 第一非空行默认作表头 | 按区域识别说明行、多级表头、合并单元格、单位和空列。多表区禁止混行 |
| PPT/PPTX | 文本随形状序列聚合，表格独立 | 页标题绑定正文、图注及表格，再按版面分组。双栏和隐藏页单测 |
| HTML、DOC、RTF、ODT | 降级为文本，结构信息有限 | 优先恢复 HTML 标题树、列表和表格，旧格式保留降级标志 |
| 父子召回 | [来源白名单](https://github.com/lirji/langchain4j-platform/blob/15a6068/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle/SourceProvenance.java#L11-L23) 未列出 parent_text | 分别测试 ES 单路、向量单路和融合路径。验证父块展开、授权和版本一致性。仅凭白名单无法断定检索失败 |

## 离线对照

按[技能说明](AGENT_SKILLS.md)准备环境。以下是合成边界反例，用来验证检查器能发现问题，不是完整的 Java 解析回放。

```bash
scripts/agent-skills run document-fidelity < .agents/skills/document-fidelity/references/chunking.json
```

预期退出 1，exactRate 为 1 但 boundaryPassRate 为 0。三个告警分别为 split_context、anchor_lost 和 line_range。比较候选策略时冻结文件版本、标注和权限快照，按文件类型分别计算原文重组、片段业务键覆盖、精确行号、规则与例外共现、超预算和失败数量。单列每文档片数、重复字符与 Token 开销。跨块仅在实际检索会展开同一父块时才填 parent。

模型就绪后在独立索引做同查询对照，比较 Recall@3、MRR、引用精度、越权数、延迟与费用。对每个失败保留原始文件位置。仅在确认质量收益和重建成本后再安排存量迁移。本次未修改 Java 切片器，也没有重建索引。
