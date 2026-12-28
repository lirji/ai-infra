# 切片复验记录 · 15a6068

2026-12-28，Java 21，组件级合成样本。对应[调查记录](../CHUNKING_AUDIT.md)与[重构方案](../CHUNKING_REFACTOR.md)。以下是重构前的观察值，**不能用作修复后的通过条件**。这些实验未启动应用、调用模型、访问业务数据或写入索引。

## 复验结果

| 场景 | 基线观察 |
| --- | --- |
| 普通正文、结构正文 | 两个入口各产生 3 片，各有 2 片不能严格编码为 UTF-8 |
| 上限设为 1 | 纯正文返回 3 片，结构化入口抛出 `DocumentParsingException` |
| Markdown 代码尾片 | 287 个 x 的围栏代码后接空行和标题，切片出现 `text cannot be null or blank` |
| 随机代码块 | 种子 8537，共 4,000 例。3,402 例满足当前检查，598 例抛出空白片异常，其他异常和输出不一致各 0 |
| 表格长字段 | 4 片长度依次为 8、300、300、270。第 1 片只含键列，后两片没有 A001 |
| XLSX 真实容器 | 隐藏列和隐藏表的两处标记都进入切片。可见表只有表头假设告警，隐藏表另有 `HIDDEN_SHEET_OR_ROW_INCLUDED` |
| 合成同键冲突 | `WEIGHTED_MAX`、`RRF` 均输出 1 条，正文为 `public-text`，`shared=false` |
| 同名引用 | 直接调用注入器，保留 A，遗漏 B。此调用独立于主查询 |
| 父块范围 | Markdown、DOCX、PDF 分别产生 4、3、2 个独立父块。Markdown 管道表格未识别为结构表格 |
| TXT | 94 行分成 3 片，三片的位置都写成 1–94 |
| 增强调用预算 | 默认配置下单独预检 128 次通过，129 次拒绝。未测试实际模型调用 |

随机样本每三例中有一例追加长短不同的尾部空格，特意提高空白边界的出现频率。检查只覆盖拼接、非空、字符上限及代理对边界。**598/4,000 不能推断线上失败率**。同键冲突由调用方显式构造，未模拟生产文档 ID 生成、授权与版本过滤。

## 运行方法

从 Ai-Infra 根目录运行。示例假定两个仓库为本机相邻检出，可将 `PLATFORM` 改为关联仓库路径。使用已配置项目依赖的可信检出，需 JDK 21、Maven、Python 3 及平台构建所需的本地依赖。脚本从下方 Java 示例编译临时探针，依赖路径来自本次 Surefire 报告。固定提交检查用来避免误把其他版本的结果写回基线。

```bash
set -e
REPORT="$PWD/docs/results/chunking-15a6068.md"
cd "${PLATFORM:-../LLM/langchain4j-platform}"
test "$(git rev-parse HEAD)" = 15a606820c1d8fcd05e46b53880d7d89985b5661
git diff --quiet HEAD -- knowledge-service
mvn -B -pl knowledge-service -am -Dtest=ParentChildSplitterTest -Dsurefire.failIfNoSpecifiedTests=false test
python3 - "$REPORT" <<'PY'
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

md = Path(sys.argv[1]).read_text(encoding="utf-8")
fence = chr(96) * 3
source = md.split(fence + "java\n", 1)[1].split("\n" + fence, 1)[0]
xml = Path("knowledge-service/target/surefire-reports/TEST-com.lrj.platform.knowledge.ParentChildSplitterTest.xml")
cp = ET.parse(xml).find('.//property[@name="java.class.path"]').get("value")
with tempfile.TemporaryDirectory() as tmp:
    java = Path(tmp) / "Probe.java"
    java.write_text(source, encoding="utf-8")
    subprocess.run(["javac", "-proc:none", "-encoding", "UTF-8", "-cp", cp, "-d", tmp, str(java)], check=True)
    subprocess.run(["java", "-cp", tmp + os.pathsep + cp,
                    "com.lrj.platform.knowledge.lifecycle.Probe", tmp], check=True)
PY
```

Maven 测试提供 classpath。探针打印观察值，出现预期内的旧缺陷也会正常结束，需逐项比对结果表。要对照候选版本，另行记录候选提交、配置和输出，使用同一份输入。不要修改这份历史基线来使候选通过。

## Java 复验样例

```java
package com.lrj.platform.knowledge.lifecycle;

import com.lrj.platform.knowledge.*;
import com.lrj.platform.knowledge.ingest.job.*;
import com.lrj.platform.knowledge.search.*;
import static com.lrj.platform.knowledge.lifecycle.ParsedDocument.*;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.stream.*;
import org.apache.pdfbox.pdmodel.*;
import org.apache.pdfbox.pdmodel.font.*;
import org.apache.poi.xssf.usermodel.XSSFWorkbook;
import org.apache.poi.xwpf.usermodel.XWPFDocument;

public class Probe {
    static DocumentSplitterFactory factory(String strategy) {
        return new DocumentSplitterFactory(strategy, "chars", 300, 50, 0, "gpt-4o-mini",
            "recursive", 1200, 0, 1, 95.0, 1000, 0, null);
    }

    static ParsedDocument parse(Path path) {
        var limits = new DocumentParsingProperties();
        limits.getOcr().setEnabled(false);
        return new StructuredDocumentParser(limits).parse(path, path.getFileName().toString());
    }

    public static void main(String[] args) throws Exception {
        Path dir = Path.of(args[0]);
        var f = factory("recursive");
        String text = "x".repeat(299) + "😀" + "y".repeat(500);
        for (var parts : List.of(f.create().split(Document.from(text)),
                f.split(ParsedDocument.plain(text), new Metadata()))) {
            long invalid = parts.stream().filter(s ->
                !StandardCharsets.UTF_8.newEncoder().canEncode(s.text())).count();
            System.out.println("parts=" + parts.size() + " invalid_UTF8=" + invalid);
        }
        f.setMaxChunks(1);
        System.out.println("plain max=1 actual=" + f.create().split(Document.from(text)).size());
        try {
            System.out.println("structured max=1 actual=" + f.split(ParsedDocument.plain(text), new Metadata()).size());
        } catch (DocumentParsingException e) {
            System.out.println("structured max=1 rejected " + e.getClass().getSimpleName());
        }
        code(dir);
        tables(dir);
        identity();
        locations(dir);
        for (int calls : List.of(128, 129)) {
            var work = new IngestionModelWork(new IngestionResourceProperties(), () -> {});
            try {
                work.preflightContext(0, calls);
                System.out.println("context " + calls + " accepted");
            } catch (IngestionResourceException e) {
                System.out.println("context " + calls + " rejected " + e.getClass().getSimpleName());
            }
        }
    }

    // 先走真实 Markdown 解析，再单独对代码块做可重复的边界压力试验。
    static void code(Path dir) throws Exception {
        String fence = "`".repeat(3);
        Path md = Files.writeString(dir.resolve("code.md"),
            fence + "java\n" + "x".repeat(287) + "\n" + fence + "\n\n# Next");
        var parsed = parse(md);
        try {
            factory("recursive").split(parsed, new Metadata());
            System.out.println("Markdown accepted");
        } catch (IllegalArgumentException e) {
            System.out.println("Markdown " + e.getMessage());
        }
        var splitter = new StructuredDocumentSplitter(300, 20000, null, null);
        var rng = new Random(8537);
        String[] atoms = {"中", "😄", "e\u0301", "。", "\r\n", "\n", " ", "\t", "Q"};
        int ok = 0, blank = 0, other = 0, bad = 0;
        for (int i = 0; i < 4000; i++) {
            var sb = new StringBuilder("f");
            for (int j = 0; j < i % 780; j++) sb.append(atoms[rng.nextInt(atoms.length)]);
            if (i % 3 == 0) sb.append(" ".repeat(i % 409));
            var block = new Block(CODE, sb.toString(), Location.none(), List.of(), List.of());
            try {
                var parts = splitter.split(new ParsedDocument(1, "md", List.of(block), List.of()), new Metadata());
                String joined = parts.stream().map(TextSegment::text).collect(Collectors.joining());
                if (!block.text().equals(joined) || parts.stream().map(TextSegment::text).anyMatch(t ->
                        t.isBlank() || t.length() > 300 || Character.isLowSurrogate(t.charAt(0))
                        || Character.isHighSurrogate(t.charAt(t.length() - 1)))) bad++;
                else ok++;
            } catch (RuntimeException e) {
                if ("text cannot be null or blank".equals(e.getMessage())) blank++;
                else other++;
            }
        }
        System.out.printf("seed=8537 ok=%d blank=%d bad=%d other=%d%n", ok, blank, bad, other);
    }

    // 一份长行 CSV 对照每片的键，另一份 XLSX 使用两个独立的隐藏标记。
    static void tables(Path dir) throws Exception {
        var f = factory("recursive");
        var csv = Files.writeString(dir.resolve("long.csv"), "ID,desc\nA001," + "x".repeat(840) + "\n");
        for (var part : f.split(parse(csv), new Metadata())) {
            System.out.println("len=" + part.text().length() + " key=" + part.text().contains("A001")
                + " cols=" + part.metadata().getString("source_columns"));
        }
        var data = dir.resolve("sample.xlsx");
        try (var book = new XSSFWorkbook()) {
            for (String name : List.of("visible", "hidden")) {
                var sheet = book.createSheet(name);
                var header = sheet.createRow(0);
                header.createCell(0).setCellValue("id");
                header.createCell(1).setCellValue("field");
                var row = sheet.createRow(1);
                row.createCell(0).setCellValue("item");
                row.createCell(1).setCellValue(name + "-MARKER");
                if (name.equals("visible")) sheet.setColumnHidden(1, true);
                else book.setSheetHidden(1, true);
            }
            try (var out = Files.newOutputStream(data)) { book.write(out); }
        }
        var parsed = parse(data);
        var chunks = f.split(parsed, new Metadata());
        System.out.println("hiddenColumn=" + chunks.stream().anyMatch(x -> x.text().contains("visible-MARKER"))
            + " hiddenSheet=" + chunks.stream().anyMatch(x -> x.text().contains("hidden-MARKER"))
            + " warnings=" + parsed.warnings().stream().map(w -> w.code() + "@" + w.location().sheet()).toList());
    }

    // 直接构造相同融合键，避免误把组件反例表述为服务端越权。
    static void identity() {
        var pub = new RetrievalHit("v", "D#v1#0", 0.8, "D", "sample", null, "0", "1", "public-text", "vector", true);
        var own = new RetrievalHit("e", "D#v1#0", 0.9, "D", "sample", null, "0", "1", "tenant-text", "es", false);
        for (var strategy : FusionStrategy.values()) {
            var hits = new HybridFusionService().fuse(List.of(List.of(pub), List.of(own)), strategy, 60);
            System.out.println(strategy + " hits=" + hits.size() + " first=" + hits.getFirst().text()
                + " shared=" + hits.getFirst().shared());
        }
        var sources = new ArrayList<Content>();
        for (String id : List.of("A", "B")) {
            var m = new Metadata().put("docId", id).put("file_name", "policy.pdf").put("index", "0").put("version", "1");
            sources.add(Content.from(TextSegment.from("TEXT-" + id, m)));
        }
        var msg = (UserMessage) new TaggedSourceContentInjector().inject(sources, UserMessage.from("Q"));
        System.out.println("A=" + msg.singleText().contains("TEXT-A") + " B=" + msg.singleText().contains("TEXT-B"));
    }

    // 只测常规段落、原生文本页和源行号，不依赖 OCR 或模型。
    static void locations(Path dir) throws Exception {
        var md = Files.writeString(dir.resolve("policy.md"),
            "# 退款\n\n七天内。\n\n但定制品除外。\n\n|编号|天数|\n|---|---|\n|A|7|\n");
        var word = dir.resolve("policy.docx");
        try (var doc = new XWPFDocument(); var out = Files.newOutputStream(word)) {
            for (String line : List.of("退款", "七天内。", "但定制品除外。"))
                doc.createParagraph().createRun().setText(line);
            doc.write(out);
        }
        var pdf = dir.resolve("policy.pdf");
        try (var doc = new PDDocument()) {
            for (String line : List.of("Refund within seven days.", "Except custom items.")) {
                var page = new PDPage();
                doc.addPage(page);
                try (var content = new PDPageContentStream(doc, page)) {
                    content.beginText();
                    content.setFont(new PDType1Font(Standard14Fonts.FontName.HELVETICA), 12);
                    content.newLineAtOffset(60, 700);
                    content.showText(line);
                    content.endText();
                }
            }
            doc.save(pdf.toFile());
        }
        var f = factory("parent-child");
        for (Path path : List.of(md, word, pdf)) {
            var parts = f.split(parse(path), new Metadata());
            System.out.println(path.getFileName() + " " + parts.stream().map(s ->
                s.metadata().getString("source_kind") + "@" + s.metadata().getString("parent_id")).toList());
        }
        var txt = Files.writeString(dir.resolve("lines.txt"), IntStream.rangeClosed(1, 94)
            .mapToObj(n -> "L%05d".formatted(n)).collect(Collectors.joining("\n")));
        for (var part : factory("recursive").split(parse(txt), new Metadata()))
            System.out.println("TXT " + part.metadata().getString("source_line_start") + "-"
                + part.metadata().getString("source_line_end"));
    }
}
```
