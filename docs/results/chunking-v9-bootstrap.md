# Chunking v9 第十一批 · 非空分区 G0 候选登记

2026-12-28。[第十批只读盘点](chunking-v9-routing.md)之后，新增在隔离管理实例中冻结存量清单的能力。适用于能够停止旧写入、核实来源和历史授权的小分区。生产保持 v8。

## 操作与恢复

平台[接入手册](https://github.com/lirji/langchain4j-platform/blob/main/docs/对话与检索/可靠入库接入.md)列出角色、审批和配置要求。先在外部隔离旧读写、后台同步、清理及工作进程，核对历史删除、隐藏内容、原件可见范围和实时授权。仅查询当前登记无法证明过去没有遗漏。无法核实时保持隔离，禁止签发批准摘要。

在平台目录运行以下只读命令。

```bash
deploy/knowledge-generation status
deploy/knowledge-generation inventory --dry-run
deploy/knowledge-generation bootstrap --dry-run
```

预览返回 PREVIEW。审批人核实清单后，在服务端配置批准号与预览的 digest。它绑定分区、G0、规格、盘点摘要和排序后的文档来源映射。命令不能自行指定分区、代次、模板、操作者或批准号。只有在获批窗口才执行下列登记。

```bash
deploy/knowledge-generation bootstrap --apply "$APPROVED_DIGEST"
```

- 原件按字节和摘要核对。活跃文档必须有唯一当前任务，授权、登记和任务要求的其他目标均成功。保留任务、未决写入、缺失原件、无对应任务的墓碑和未确认删除都会阻止登记。单次沿用文档、任务和保留各 1,000 条及原件 256 MiB 的限制。
- [登记服务](https://github.com/lirji/langchain4j-platform/commit/dcd617f)复用入库来源修订算法，保留业务版本，初始序号为 0。每页最多 20 项，Redis 条件提交同时写入进度、操作者摘要、批准号及回执。条件包含模板审批和无活动指针。正常业务初始化不能越过待接管标记。
- 中断后保持隔离。用相同身份、批准号和摘要重试，核对已提交前缀，从未完成页继续。每次恢复仍需重新核验全部原件。完成前再比较一次清单。状态命令的 BOOTSTRAP 表示存在待接管任务，只有登记响应 STAGED 确认本次登记完成。
- 删除、覆盖、原件或模板变化时停止。旧摘要不能用于新清单。保持停读，核实双侧屏蔽并重新盘点。已冻结清单暂不自动替换，不得手工删标记继续。跨 Redis、MySQL 与 S3 的多次读取无法提供分布式快照。
- 只有内部构建器可以登记与当前清单匹配的 G0 投影。演练使用测试投影和真实 S3 证据对象。候选字段与在线字段隔离，无活动指针、无业务版本变化，不授予用户新权限。管理接口没有开放切换、清理或投影写入参数。

## 复验

平台执行 `bash deploy/test-v9-migration.sh`，依赖及容器范围见[第九批报告](chunking-v9-runtime.md)。再在 Ai-Infra 运行以下命令。

```bash
python3 -B tests/chunking_v9_bootstrap.py ../LLM/langchain4j-platform/knowledge-service/target/v9-bootstrap.json
bash scripts/ci
```

[独立核对](../../tests/chunking_v9_bootstrap.py)固定期望为一条有效文档、零墓碑，检查前后摘要一致、状态顺序及输出字段，另含九个反例。它不重算原件摘要。CLI 通过回环 HTTP 回放导出，控制器、[角色过滤器](https://github.com/lirji/langchain4j-platform/commit/9e626c0)分别测试。隔离演练复用合成任务与原件，并为 G0 创建独立空目录。

最终平台归档 9e626c0 完成知识服务 167 项和会话服务 8 项隔离测试，无跳过，十组导出独立检查通过。定向复验 11 项全部通过。此前 dcd617f 的知识、会话及上游模块常规回归共 1,169 项，1,132 项通过、37 项跳过。两次套件有重叠。Ai-Infra 的 `bash scripts/ci` 通过，包含 16 项技能测试。沿用哈希向量，Qdrant 客户端 1.17.0 对服务端 1.19.2 报不兼容，MySQL 8.4 超出当前 Flyway 已验证范围。

**生产切换保持 HOLD。** 自动停写、历史权限和隐藏内容证明、冻结期间删除的双侧同步、候选替换、真实 G0 全量索引构建、影子验收和首次激活均未完成。跨代清理、图谱、灾备和真实硬件模型验收仍需单独进行。
