# Chunking v9 第二批逐句证据复验

2026-12-28，接续[首批记录](chunking-v9.md)。平台提交 [a8e0918](https://github.com/lirji/langchain4j-platform/tree/a8e09182fcb21972e139ba51d1881e0073a5f9b4/knowledge-service)，评测提交 [05326e9](https://github.com/lirji/ai-infra/tree/05326e9d86b6feecbcce6781457a022c66faf594)。对应[实施清单](../chunking-v9/IMPLEMENTATION.md)的 V9-01、02、06、08、09、11、15 相关子项。

**隔离联验已通过，生产放行仍为 HOLD。** 新入口只供可信平台代码与离线验证使用。未修改旧 HTTP 协议、生产配置、存量索引、凭据、数据库或部署。默认 v8 路径继续运行。

## 验证范围

| 能力 | 本批实测 | 限制 |
| --- | --- | --- |
| 规格 | 从切片工厂、OCR、解析限额和制品摘要生成规格。阈值与片数改变会影响身份，临时路径不会 | 仍需由正式受控清单提供模型、模板和存储制品身份 |
| 来源回放 | 递归、Markdown 标题、父子、语义四种策略按原文区间规划。重复句、双层重叠、语义失败回退、CRLF 和字素边界有断言 | 语义边界由本地替身驱动，未衡量真实检索质量 |
| 必需证据 | 规则与例外跨片仍共同选取。合并父文保留各物理单元，重复标题分开。超出额度整组排除。多行代码定位落在实际行 | 条款关联只覆盖明确限制词和可核实邻接关系。未核实 OCR 不作为精确证据 |
| 已确认表格 | 长字段跨片仍回到同一完整原值和键。CSV 转义不进入原始引用。未确认表头拒绝规划 | 信任调用方确认单表和首行表头。多级表头、复杂续行、企业模板绑定仍未完成 |
| 归档 | 固定证据前缀，完整身份摘要隔离。按命中读取根、目录页和内容包。条件写入、相同内容重放、损坏、错代和请求超限有断言 | 只生成受控证据归档。原件、准备快照和检索索引尚未联动提交 |
| 读取 | 已登记投影绑定根摘要。未登记、未授权或过期身份读取对象次数为零。读取过程中删除或撤权会阻断结果 | Redis 与 MinIO 是临时真实实例，主体权限由测试替身提供。尚未验证独立最小权限账户、生产 IAM 或会话输出 |

## 本地复验

在 Ai-Infra 根目录执行。需要 JDK 21、Maven、Python 3、Docker，以及本地已有的 redis:7-alpine 和 quay.io/minio/minio:latest 镜像。脚本使用回环随机端口和一次性凭据，只创建并回收本轮临时实例。缺少可验证的隔离环境时不能声称对象联验通过。

```bash
set -eu
PLATFORM="${PLATFORM:-../LLM/langchain4j-platform}"
(cd "$PLATFORM" && deploy/test-chunking-v9.sh --with-objects)
python3 -B tests/chunking_v9.py "$PLATFORM/knowledge-service/target/v9-synthetic-selection.json"
python3 -B tests/retrieval_evidence.py
```

联验脚本 72 项通过，无跳过。脚本还核实 Surefire 真实执行了 Redis、MinIO 和联合测试。未指定 `--with-objects` 时不能用上次的合成文件宣称重新完成联验。Java 只在测试目标目录导出固定示例。独立标注固定两句为“七天内可退。”与“定制品除外。”，范围分别为同一单元的 [0,6) 和 [6,12)。重复内容测试另验证了跨目录页的末组身份及偏移 1788。

## 接口与预算

- [切片入口](https://github.com/lirji/langchain4j-platform/blob/a8e0918/knowledge-service/src/main/java/com/lrj/platform/knowledge/DocumentSplitterFactory.java)的 `plan` 接受校验后的预览、已确认表区和共享工作预算。表区键为从 0 开始的块号，值为依次排列的键列下标。空列表仅表示允许推断，不能代表表头已经自动识别。
- [归档实现](https://github.com/lirji/langchain4j-platform/blob/a8e0918/knowledge-service/src/main/java/com/lrj/platform/knowledge/evidence/EvidenceArchive.java)按每页 128 片组织，每组最多 64 个范围，根 32 KiB、页 64 KiB、包 256 KiB、每投影 32 MiB。单次读取最多 32 个对象及 2 MiB。不得由客户端拼接对象路径或提供授权结论。
- [跨仓检查](../../scripts/chunking_v9.py)保留旧的 hits 输入，新增 archives 输入，两者互斥。受控用例另提供 status、allowed 和 gold。allowed 中包含独立的 64 位十六进制 profile。精确评测拒绝不完整选择、越权、同代多规格、疑似 OCR 以及错误投影，遗漏例外计为未命中。实际输入含原文，仅限受控环境。合成文件与独立标注的组合见[测试](../../tests/chunking_v9.py)。

完整上线还需要模板与复杂行恢复、正式任务绑定、授权与读写角色分离、检索和会话接入以及多存储迁移演练。不能根据本次联验解除启动保护。
