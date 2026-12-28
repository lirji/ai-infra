# Chunking v9 首批离线实现与复验

2026-12-28，平台 [c0067e6](https://github.com/lirji/langchain4j-platform/tree/c0067e6e0b7b99c55d2f37f033a34c07f80edf66/knowledge-service)，Ai-Infra [806559c](https://github.com/lirji/ai-infra/tree/806559c871740e4874c15dce11c2449d0c22cff6)。[设计](../CHUNKING_V9.md)及[任务清单](../chunking-v9/IMPLEMENTATION.md)仍是目标。**线上处理保持 v8。生产放行状态为 HOLD。** 当前服务在未装配受管目录时拒绝非默认的代次模式、证据模式及 v9 表格策略。

## 可复验的范围

| 路径 | 已验证 | 尚缺 |
| --- | --- | --- |
| V9-00、01 | 种子 8537 的 4,000 个代码块逐字还原，配置顺序不影响身份，同维不同模型制品不共用空间，停读后旧视图失效 | 完整生产配置映射与真实模型制品核对 |
| V9-02、06 | 独立子进程生成 v2 账本，父进程核对物理单元与 UTF-16 范围。两处同句可区分，规则和例外超限整组退出 | 全部分片策略的变换回指、跨块复杂关系、对象证据包和会话复核 |
| V9-03 | 指定列或受控字典选键，24 行报价四维身份，重复和空键回退，长值先切后转义，按行列回放 | 需先由调用方确认表区与表头。多层表头、受权模板绑定和复杂合并单元尚未完成 |
| V9-04、05 | 原生单栏 PDF、重复表头和连续显式序号，正例 80 分。测试差值不足、单位冲突和累计漂移。只输出判定 | 复杂多栏、旋转与扫描页的词框映射、真实断行拼接及逐格覆盖。暂不改写原页 |
| V9-08、16 部分原语 | 独立 Redis 与内存执行相同目录往返。更新、删除、旧写、重复回执、封存失效和反向切换 | 未绑定生产角色、租约、授权及各存储。测试调用者提供清单摘要与水位，没有证明真实清单完整性 |
| V9-15 部分评测 | 独立核对每个命中的分区、代次、文档版本、投影和完整有序范围组，含正确答案之后的越权命中 | 尚需受控导出、真实影子流量、服务指标和企业独立标注 |

目录演练从 G0 的纪元 7 开始，在水位 103 切到 G1。更新到 v3 后，冻结水位 106 又发生删除，旧批准被拒绝。解封、重新核验至 107，回到 G0 时纪元为 9。只剩 d1/v3 可见，d2、d3、d4 均不可见。这仅验证目录条件提交，未执行[整套迁移手册](../chunking-v9/MIGRATION.md)的首次接管、多存储追平、撤权及 14 类故障。

## 复验方法

在平台仓库根目录使用 JDK 21、Maven 和本机已有的 redis:7-alpine 镜像。脚本创建独立容器、随机回环端口并在退出时停止，不需要业务地址。

```bash
deploy/test-chunking-v9.sh
```

封存校验补强后，这组测试共 58 项，全部通过。较早的模块回归使用独立 Redis 并执行 `mvn -B -pl knowledge-service,conversation-service,database-migrations -am test`，1,094 项中通过 1,063 项、跳过 31 项。两轮有重叠。跳过项包含外部存储、授权、模型和打包条件。另用新打包的 Boot 服务 JAR 复跑 ParsingArtifactTest 通过，并直接调用其 ParsingProcessMain 验证 v2 CSV 六个来源单元及前导零。默认 Maven 未传专用 Redis 端口时会跳过真实目录用例。

在隔离的 MySQL 8.4、MinIO 和 Elasticsearch 8.15.3 实例上追加执行 PreparedIngestionPersistenceTest 两项和 StructuredProvenanceEsTest 一项，全部通过。覆盖既有准备结果复用、对象传输和来源字段读回。实例已清理，未使用业务库。这三项不计为 v9 多目标投影验收。

平台离线入口为 `ChunkingPreview.inspect`，用完需关闭实例。返回的 `resolve` 以单元编号和 UTF-16 偏移选证据组，`table` 仅用于确认首行是表头的单张表，`links` 返回相邻页判定。示例见 [ChunkingPreviewV9Test](https://github.com/lirji/langchain4j-platform/blob/c0067e6/knowledge-service/src/test/java/com/lrj/platform/knowledge/lifecycle/ChunkingPreviewV9Test.java)。该入口不发布索引。

在 Ai-Infra 根目录运行以下检查。

```bash
python3 -B tests/retrieval_evidence.py
python3 -B tests/chunking_v9.py
```

受控离线评测可执行 `python3 -B scripts/chunking_v9.py < cases.json`。输入为 JSON 数组，每条用例提供独立授权清单 allowed、标注 gold、有序命中 hits 和状态 status。身份字段与范围组见[合成输入](../../tests/chunking_v9.py)。逐段 text 仅保留于受控输入，输出仅含统计值。缺失完整证据退出 1，错误或越权输入拒绝评分。不要把内部投影身份作为公开检索 API 字段，也不要提交企业原件、身份或授权集合。

## 接续

先将来源范围传入全部切分策略，完成表区与模板绑定、跨页物理单元还原和证据包，再接正式任务及读写路径。V9-07、09–14、17 尚未交付。只在受管读写、迁移验收及跨服务复核全部通过后解除相应启动保护。V9-18 仍需真实模型、设备、授权和企业语料。
