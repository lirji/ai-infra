# Chunking v8 首批实施与复验

2026-12-28，关联平台 [Java 实现](https://github.com/lirji/langchain4j-platform/tree/d03f4e9f11a3e572cd6e83bdc2dd18ccb32a0ed4/knowledge-service)，对照 [15a6068 基线](chunking-15a6068.md) 与 [C01–C19](../CHUNKING_AUDIT.md)。范围为本地合成文档、模型替身与隔离 Elasticsearch。未读取企业原件、重建历史索引或切换流量。

平台服务及依赖共 1,077 项，1,047 项通过，30 项跳过。追加重复标题隔离并按工作表合并公式告警后，定向复验 70 项全部通过，包含独立 Elasticsearch 8.15.3。两轮有重复用例，不累加。

## 样本结果

| 检查 | v8 结果 | 适用边界 |
| --- | --- | --- |
| 编码与片数 | 两个正文入口各出 4 片，非法 UTF-8 均为 0。上限为 1 时两个入口均拒绝 | 递归策略，字符窗口 300，重叠 50 |
| 代码 | 尾空行样本通过。种子 8537 的 4,000 例全部还原，空片异常、内容不一致、其他异常均为 0 | 长空白在内部元数据保存，复原使用 `restoreCode`，单拼检索正文不保证保留空白 |
| 长表格与隐藏内容 | 3 片长度 300、300、280，全部携带 A001。隐藏列、隐藏表标记均未入片 | 首列是行锚点。单测另覆盖隐藏行、缓存公式以及可见工作簿的数值 |
| 分区与引用 | 两种融合各保留公共与私有 2 条结果。同名文档 A、B 都可引用 | 额外单测覆盖强制授权下有读权但缺版本的命中 |
| 父文与定位 | Markdown、DOCX、PDF 例外条款与规则共享父文，管道表独立。TXT 三片分别定位 1–42、35–77、70–94 行 | 需启用父子策略。PDF 样本为相邻原生文本页，第二页有明确例外提示 |
| 增强预算 | 128 次预检通过，129 次整文拒绝 | 继续沿用硬限制，未调用模型 |

## 接入和未决项

- C01–C08 的上述反例已有回归。嵌套表格、复合键、跨页续表、复杂阅读顺序及业务条款关联仍需逐类标注。代码恢复只覆盖获准导入的解析块。
- C09–C12 的主查询通过 `includeContext` 请求父文，子片证据仍用 `text`。父文随子片存储，单条 8192、每请求 16384 个 UTF-16 单元，额外存储成本待测。向量、内存关键词与真实 ES 均检查内部父文传递。父文内其他句子尚无独立引用映射，不能将整段归到同一子片。缓存和完整回答质量仍需专项验证。
- C13–C16 已增加检查点、更新文档的编辑权复核、快照嵌入配置与可见性策略校验，以及强制授权场景的版本过滤。模型名称不变而权重变化仍需独立代次。旧快照缺可见性标记会被新工作进程拒绝，须先排空或隔离。既有索引可能仍含隐藏内容。
- C17–C19 仍需按[方案](../CHUNKING_REFACTOR.md)验证多存储故障、租约和发布、配置漂移、真实模型输入及容量。新增 `rag.query.parent` 观察展开与仅返回子片的次数。准备阶段的切片统计不代表已可查询。尚未完成隔离代次迁移与回滚演练。

## 复验方法

从 Ai-Infra 根目录执行。沿用基线的 Java 输入，调整两处验证方式，捕获纯正文超限拒绝，并用内部还原方法比对代码。需要 JDK 21、Maven、Python 3 和平台依赖。平台服务回归使用 `mvn -B -pl knowledge-service,conversation-service -am test`。只有提供隔离测试实例的 `KDP_ES_TEST_URL` 时，真实 ES 测试才会创建并清理随机测试索引。

```bash
set -e
REPORT="$PWD/docs/results/chunking-15a6068.md"
cd "${PLATFORM:-../LLM/langchain4j-platform}"
test "$(git rev-parse HEAD)" = d03f4e9f11a3e572cd6e83bdc2dd18ccb32a0ed4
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
old = 'System.out.println("plain max=1 actual=" + f.create().split(Document.from(text)).size());'
assert source.count(old) == 1
source = source.replace(old, 'try { ' + old + ' } catch (DocumentParsingException ok) { System.out.println("plain max=1 rejected"); }')
source = source.replace('map(TextSegment::text).collect', 'map(SourceProvenance::restoreCode).collect')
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
