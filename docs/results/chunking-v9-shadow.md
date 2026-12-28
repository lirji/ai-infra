# Chunking v9 第十三批 · 影子对照和重建监控

2026-12-28。生产保持 v8。平台[实现](https://github.com/lirji/langchain4j-platform/commit/b097e4f)和[操作说明](https://github.com/lirji/langchain4j-platform/commit/cbc6fcb)包含双代对照、只读证据回查、后台监控和可选采集目标。

## 对照边界

在平台目录执行 `bash deploy/test-v9-migration.sh`，沿用[第十二批](chunking-v9-rebuild.md)的临时组件。测试将已批准的合成清单固定到活动代与已追平的候选代，预置同一向量和授权范围。逐项核对前三名的版本、制品摘要以及 S3 归档中的原始位置和文本。每题的必需范围须落在同一证据组。发生撤权、超时、审批摘要不符、源代切换、清单变化或证据读取不完整时中止。

- 文档命中与证据命中分开。没有证据命中的题计入总数，MRR 贡献为零。候选任一排名变差即计为逐题退化，不用均值抵消。两个目标同时缺失也要记录。
- 真实双索引验证使用临时 Qdrant、MinIO、Redis、MySQL、IAM 和单文档合成原件。标注独立指定第一行范围。另将同一原文标成错误页，要求文档命中且证据未命中。固定样本由测试夹具批准，未连接业务审批。没有真实模型调用。
- 仅有私有向量检索的隔离对照。混合授权仅由离线程序验证。ES 混排、跨分区在线影子查询、逐类企业样本和真实容量未验收。无普通用户影子路由，不影响记忆和回答。
- 输出 `knowledge-service/target/v9-shadow.json` 只含样本数、排名汇总、退化和缺失计数、清单摘要、回执摘要及 HOLD。回执绑定作业、实际命中投影、片号和排名。未审批报告不能作为封存依据。

## Ai-Infra 独立评测

```bash
python3 -B tests/chunking_v9_shadow.py ../LLM/langchain4j-platform/knowledge-service/target/v9-shadow.json
python3 -B tests/chunking_v9_shadow.py --stdin < /path/to/controlled-input.json
```

第一条命令对照固定单文档汇总与摘要格式，不从汇总反推命中。第二条使用[独立入口](../../tests/chunking_v9_shadow.py)读取受控 JSON，调用[逐题检查](../../scripts/retrieval_evidence.py)重算分数。输入形状参见 `fixture()`。清单必须来源于独立批准的标注库，调用方负责来源校验。

| 输入 | 核对内容 |
| --- | --- |
| manifest | 每题唯一标识、主体、查询引用、连续序号、分区集、两侧视图、获准版本与制品、独立金标 |
| observations | 每题两侧的状态、视图和前三项命中，拒绝未采集、超时、部分返回、降级和越权 |
| ranges 与 groups | 单元、半开范围、页、行、列、有序复合键和精确原文 SHA-256。相同正文的不同页仍算未命中 |
| private 与 mixed | 私有样本拒绝公共结果，混合样本显式列出 public 和私有分区。相同文档标识按分区分别授权 |

## 监控和告警

在平台的 Prometheus 目录按接入说明声明专用 worker 采集目标。默认空目标，未抓取时没有样本。监控只使用固定阶段、方向和结果标签。日志可用回执摘要关联，不记录原文、业务键、用户或授权清单。

| 信号 | 处理 |
| --- | --- |
| 水位差、扫描标记 | 扫描完成且无积压才能进一步核对。目录原值优先 |
| 持续 1 分钟观察到超过 300 秒无进展 | 核对在线配额、租约、原件和连续日志。实例重启会重置计时 |
| 未决保留持续 10 分钟 | 查任务与外部写入结果，禁止手工放行 |
| 10 分钟内重建页失败估计增量达到 3 | 查批写失败、模板撤销、版本或目录冲突 |

[规则](../../monitor/rules.yml)与[规则回归](../../monitor/rules-test.yml)覆盖触发和恢复。阈值仅供隔离测试。未对常驻环境开启重建或采集，也没有配置对外通知。

## 本机 Docker 与复验结果

使用 Docker Desktop 已有断网业务沙箱。先从平台 5282748 干净归档构建知识与会话服务并备份任务库，确认无入库任务，独立迁移至 V13。知识服务重启清空了内存索引，首次探测未命中。比对容器快照与本机持久清单后重新载入 12 份合成文档，再次验证通过。后续只更新知识服务至 b097e4f，平台 cbc6fcb 仅改文档。

| 常驻容器 | 构建提交 | 容器内 JAR 的 SHA-256 前 16 位 |
| --- | --- | --- |
| knowledge_text | b097e4f | 00d3f52e91a54b34 |
| chat | 5282748 | 97cf8b1ba4d78af5 |

两轮 `scripts/test-business-stack verify` 各完成 5,050 个业务场景，含 200 个 RAG 场景。另核对固定 48 题，Recall@3 为 1.0，MRR 为 0.98958。复查 `scripts/test-business-stack status` 时 8 个服务返回 200，7 项依赖正常。沙箱不发布宿主端口，使用现有本机模型配置。保留本机私有回退副本，未重启共享依赖，未操作生产。

平台 b097e4f 的独立归档通过知识专项 180 次、重启后续办 1 次和会话专项 8 次。常规回归 `mvn -B -pl knowledge-service,conversation-service -am test` 共 1,180 项，1,141 通过，39 跳过。不同套件不累加。12 组导出独立检查通过。Ai-Infra 本机 `bash scripts/ci` 通过，含 16 项技能测试。单题双代回执两侧文档与证据排名均为 1，无退化，结论仍为 HOLD。沙箱检索分数与双代隔离验证来自不同样本。

平台 Prometheus 配置及 11 条规则使用本机 promtool 3.5.0 通过静态检查。平台 [3accebd](https://github.com/lirji/langchain4j-platform/commit/3accebd) 补齐三条告警的处置说明并统一标签格式。仓库可观测性检查通过，Compose 指定的 promtool 2.55.1 通过配置及 11 条规则检查，2.55.1 与 3.5.0 均通过 generation-test.yml 的触发与恢复测试。隔离演练沿用 Qdrant 客户端 1.17.0 和服务端 1.19.2 的不兼容警告，MySQL 8.4 超出当前 Flyway 已验证版本范围。
