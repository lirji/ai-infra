# Chunking v9 第十批交付与复验

2026-12-28。在[第九批隔离演练](chunking-v9-runtime.md)基础上，向量与全文召回改由同一服务自动选择已登记的物理代次。新增存量接管前的只读盘点。生产仍使用 v8。

## 本轮改变

- [自动路由](https://github.com/lirji/langchain4j-platform/commit/b6a8c42)在请求开始时捕获分区、代次、纪元、停读栅栏、规格与向量空间。普通查询、两跳查询和逐句证据走同一检索实现。跨分区拒绝访问，未知目标禁止回落旧集合。受管路径只用已绑定的私有向量和 ES 客户端，不合并公共库、旧内存镜像或图谱。上传任务复核原代次，每批写入前后检查视图。
- 并行召回后的候选按文档去重，每组最多 64 个文档。一次 Redis HMGET 取路由和对应的文档、制品投影。65 个不同文档及一个重复文档的错误制品只需两次批量读取，字段数分别为 129 和 3，另有视图复核。重排后重新核对权限和版本。两跳结果返回前复核原始锚点。同代停读再恢复也会使旧请求失效。
- [接管前盘点](https://github.com/lirji/langchain4j-platform/commit/a9ce1b9)独立读取包含墓碑的 Redis 登记、租户 MySQL 任务、目录写入保留和 S3 原件。原件按大小和 SHA-256 核验，检查前后比较两次清单。缺件、摘要错误、未决任务、无匹配任务的保留和状态冲突均需处理。原请求重试可重新匹配保留，不自动释放未知写入。首次建代会拒绝只有墓碑的分区。
- [隔离测试](https://github.com/lirji/langchain4j-platform/commit/d426dcf)保留一套普通服务实例随指针切换，额外使用固定候选客户端做反向验证。候选构建和指针切换仍由隔离演练程序驱动，调用者不能通过查询参数指定代次。

## 配置和操作

[平台接入说明](https://github.com/lirji/langchain4j-platform/blob/main/docs/对话与检索/可靠入库接入.md)记录实际开关与命令。业务实例在已启用隔离 v9 的前提下显式设置 `app.rag.v9.routing=true`，使用 Qdrant 和 ES。管理实例与业务实例分开部署。每份目标配置固定分区，最多八代，各代独占物理集合与索引，向量空间必须与部署制品一致。维度相同不能证明模型一致。示例中摘要占位符必须换成实际值。

```json
[
  {"generation":"G1","profile":"<规格摘要>","space":"<向量空间摘要>","dimension":64,"collection":"example_g1","index":"example_g1"},
  {"generation":"G2","profile":"<规格摘要>","space":"<向量空间摘要>","dimension":64,"collection":"example_g2","index":"example_g2"}
]
```

将上面的数组作为服务端 `app.rag.v9.targets`。旧单库模式不读取此设置。启用前核实物理资源归属、Qdrant 维度和 ES 映射，禁止两个分区共享测试集合。

管理实例要求 JDBC、Redis、S3，身份具备 ingest 与对应的 v9.generation.status 或 v9.generation.inventory 权限。通过安全环境注入 V9_ADMIN_ORIGIN、V9_INTERNAL_TOKEN 和 V9_ADMIN_TOKEN，不写入仓库或命令参数。命令不跟随重定向。远程连接要求 HTTPS，本机回环 IP 可用 HTTP。

```bash
deploy/knowledge-generation status
deploy/knowledge-generation inventory --dry-run
```

盘点只允许一个并发请求。文档、任务和保留各限 1,000 条，原件合计最多 256 MiB。超过限制或盘点中状态发生变化时拒绝签发完整报告。应在已确认停写的窗口执行，两次读取不能提供跨数据库事务快照。

| 返回值 | 含义 |
| --- | --- |
| 0 | 命令通过自身检查。非空分区仍需执行独立接管流程 |
| 1 | 本机配置、连接或报告结构无效 |
| 2 | 不支持的命令或参数 |
| 3 | 管理实例未接受请求或依赖不可用 |
| 4 | 盘点发现未决写入、保留不匹配或原件等清单差异 |

## 复验与限制

在平台仓库执行 `bash deploy/test-v9-migration.sh`，前置资源见[第九批报告](chunking-v9-runtime.md)。在 Ai-Infra 目录执行以下命令。

```bash
target=../LLM/langchain4j-platform/knowledge-service/target
python3 -B tests/chunking_v9_inventory.py "$target/v9-inventory.json"
python3 -B tests/chunking_v9_migration.py "$target/v9-roundtrip.json"
bash scripts/ci
```

[独立盘点检查](../../tests/chunking_v9_inventory.py)验证首代发布后可见文档、任务、核验原件各一份，墓碑、未决写入、保留差异和原件缺口均为零。动态摘要只验证格式。无参数执行使用自身固定样例和 12 个负例。命令行协议通过本机 HTTP 测试端点回放真实导出，权限和初始化保护由控制器测试单独覆盖。

平台 d426dcf 的干净归档完成隔离演练，知识服务 163 项、会话服务 8 项全部通过，九组独立导出检查通过。另执行 `mvn -B -pl knowledge-service,conversation-service -am test` 共 1,166 项，1,129 项通过、37 项跳过，无失败和错误。两次套件有重叠，不累加。Ai-Infra 的 `bash scripts/ci` 通过，包含 16 项技能测试。

演练使用确定性哈希向量。Qdrant 客户端 1.17.0 报告与服务端 1.19.2 不兼容（次版本相差两级），MySQL 8.4 超出当前 Flyway 已验证的 8.1 上限，目标环境仍需匹配版本复验。

**生产切换保持 HOLD。** 本轮交付只读预检和已登记目标的自动路由。非空存量的写入式接管、跨模型重建、可恢复后台作业、图谱迁移、跨代 GC、完整灾备与真实容量验收仍待完成。未调整生产 Compose、模型或硬件。
