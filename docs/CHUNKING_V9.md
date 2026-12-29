# Chunking v9 技术设计与实施入口

**当前默认行为**　知识服务的非生产新入库默认使用 v9 分块规划器。普通索引保留表格行锚和代码格式。设置 `RAG_INGESTION_PROCESSING_VERSION=knowledge-structured-v8` 可显式回退。已绑定快照不重算，历史资料不自动换版。生产仍使用 v8，受管证据归档和多代路由继续独立控制，生产放行 HOLD。

**[第十五批物理往返与冷恢复](results/chunking-v9-physical.md)及[身份与重放复验](results/chunking-v9-physical.md#身份与重放复验)，当批默认使用 v8，v9 放行状态为 HOLD。** 2026-12-29。原设计基线为 [Ai-Infra cd26031](https://github.com/lirji/ai-infra/tree/cd26031) 和 [langchain4j-platform d03f4e9](https://github.com/lirji/langchain4j-platform/tree/d03f4e9)。v8 的实测结果见[复验记录](results/chunking-v8.md)，原始约束见[重构方案](CHUNKING_REFACTOR.md)及[调查清单](CHUNKING_AUDIT.md)。下文保留设计目标。实际命令和已通过的场景以对应批次的复验报告为准。平台基线的代码默认值为 `knowledge-structured-v8`。

**[第十七批实施与联验](results/chunking-v9-integration.md)**　[方案](chunking-v9/ACCEPTANCE_PLAN.md) · [设计及用例](chunking-v9/ACCEPTANCE_DESIGN.md)。合成调岗后接管转人工复核。真实历史授权、组织接入、企业盲测、目标矩阵与异地恢复仍需按 [V9-18](chunking-v9/IMPLEMENTATION.md#v9-18-真实资源验收) 验收。该批测试运行在 v8 默认配置。

## 五项决策

| 工作 | v8 已有能力与缺口 | v9 设计和交付界限 |
| --- | --- | --- |
| P0 [逐句引用](chunking-v9/EVIDENCE.md) | 子片有位置，父文是字符串，同句重复时无法辨认出处 | 解析时登记范围，命中后按授权重建证据组，每个引用只指向实际送入回答的一组原文范围。覆盖普通、路由、流式对话 |
| P1 [复合业务键](chunking-v9/KEYS.md) | 表格按首列重复，空首列和同码异价容易错配 | 按表区选键，显式模板优先，推断需全表验证。未证实时用行定位。拆长字段保持键、列、单位和原件位置 |
| P1 [跨页续表](chunking-v9/TABLES.md) | PDF 按页提取，例外条款续接不包含表格识别 | 先恢复页内单元格，再判断相邻表区，最后单独判断断行。拿不准时保留原页、警告和复核证据 |
| P0 [索引代次隔离](chunking-v9/GENERATIONS.md) | 快照检查部分模型配置，检索和清理尚未统一绑定代次 | 分区内一个生效指针，读请求、写任务、重建和回收显式传递代次。版本、授权和投影齐备才可见 |
| P0 [迁移与回滚](chunking-v9/MIGRATION.md) | 已有任务恢复和单文档版本提交，缺整库切换证明 | 冻结清单、分批重建、追平增量、影子对照、按分区切换、反向追平、演练回切。回切不倒退文档版本或权限 |

## 系统边界

- **Java 平台**。`knowledge-service` 拥有解析、原件和证据目录、业务文档生命周期、代次路由与检索。`platform-protocol` 拥有跨服务 DTO。`conversation-service` 负责选择真实进入提示词的证据、引用核验和输出。`database-migrations` 管理任务与图存储的增量迁移。`edge-gateway` 维持现有外部入口边界。细粒度权限仍由既有授权系统判定。
- **Ai-Infra**。维护独立标注、离线比较、压测和观测说明。通过已有受控业务接口或脱敏导出验收。不得直写平台注册表、修改权限、通过评测请求指定线上物理索引。模型路由灰度与知识索引切换分开记录。
- **角色**。解析继续在 worker 的隔离 JVM 里做。ingest-api 保存任务与原件引用。query 不取得原件、准备快照或任务库读权。可选的证据对象读取只允许独立、最小范围的已发布证据前缀。combined 的删除、分享和旧入口要单测，不能只测拆分部署。
- **资源**。沿用 Java 21、现有解析器、MySQL、Redis、S3 兼容存储、现有向量和词法检索、JDBC 图谱及 Micrometer。先交付内存测试适配器和 Qdrant、ES、JDBC 图谱的隔离验证。其余现有向量后端逐个通过同一契约后开放，未支持的组合拒绝启用 v9。无需引入新服务、队列或外部识别模型。

## 数据流与身份

```text
获准原件 → 原生块、字词位置与可见范围 → 页内表区 → 相邻候选 → 暂定行
        → 表区选键与断行复核 → 来源范围 → 子片、父文计划、证据包
        → 覆盖与预算检查 → 可选增强、向量、快照绑定 → 各代次派生写入
        → 校验完整性和写入资格 → 发布当前文档或登记候选投影

可信请求 → 固定分区和代次 → 分区内多路召回 → 身份与可见版本检查
        → 融合、授权、重排 → 复核后读取证据 → 选择完整证据组
        → 本次引用清单 → 回答、脱敏、引用与可读性复核 → 输出
```

| 记号 | 语义和唯一性 |
| --- | --- |
| `P` | 服务端选择的实际存储分区。私有库为真实租户，公共库为保留分区。调用方租户、主体和实际分区分开传递 |
| `D,V,R` | 文档 ID、业务版本、不可复用的本次发布标识。`R` 在新业务写受理时固定，重放及跨代重建沿用。删除即使保留旧版本号也改变可见状态。禁止靠文件名或相同文本认定同一文档 |
| `G,F` | 分区内不可复用的物理代次 ID 和不可变配置摘要。一个配置允许重建到多个不同代次。`knowledge-structured-v9` 只描述处理规则 |
| `E,S` | 分区路由纪元与文档变更序号。切换或回切递增 `E`，业务发布或删除递增 `S`。纪元用于拒绝旧写，不写入数据身份，否则回切无法读取原投影 |
| `A` | 不可变投影标识，绑定 `(P,G,D,V,R,F)` 及一次已验证的准备结果。复用快照则复用 `A`，不同结果必须隔离。活动目录指向精确的 `A` |
| `i,spanId` | `i` 为投影内从 0 开始的子片序号，`spanId` 为该投影内的证据标识。同一原文可以属于多个子片。对话使用另一个仅本次有效的短编号 |

**不可破坏的条件**

1. 归属不明、缺版本、代次不符、已经退役、授权故障或无可验证投影的受控内容不得进入重排服务、证据展开、对话或输出。公共分区仍受服务端开关和显式文档范围限制。
2. 重建只生成派生数据。业务版本、上传人、上传时间、来源同步状态、审核发布记录、所有者关系不变。同一 `D,V,R` 在两个代次可以有不同片数。只对外显示当前代次的片数。
3. 原文、重复上下文、模型增强三者分开。便于检索的重复键、拼接分隔符和生成文字不能变成新事实。原文覆盖靠范围账本核对，禁止按字符串去重或全文搜索反推坐标。
4. 指针、登记、版本、权限各有唯一来源。切换只改变一个分区的读取决策。读者要么看到该分区的一套完整结果，要么明确失败。不能以第二路检索成功遮盖第一路越界。
5. 所有硬限制沿用现有限额或更严的上限。候选策略可降级到可验证原文。已无法保存必需信息、权限或完整性的情况必须拒绝发布。

## 配置和兼容

以下均为拟新增的类型化配置，启动时校验，环境变量在实施时显式绑定。v9 功能默认关闭。修改已建代次的解析或模型配置必须产生新规格，不能热改 `F`。

| 配置 | 默认与约束 | 生效位置 |
| --- | --- | --- |
| `app.rag.generation.mode` | `LEGACY`、`BOOTSTRAP`、`MANAGED`，默认 `LEGACY` | 所有读写角色必须识别已接管分区，发现模式与持久化状态冲突拒绝服务。禁止通过改回默认值绕过接管 |
| `app.rag.generation.backends` | 空集合，按已验证适配器配置 | 启动时核对向量、词法、图、可读证据存储和配置清单，缺项不承载相应代次 |
| `app.rag.chunking.v9.key-policy` | `OFF`、`OBSERVE`、`APPLY`，默认 `OFF` | `OBSERVE` 只统计脱敏候选，不改片。模板版本、单位与可见列规则入 `F` |
| `app.rag.chunking.v9.table-policy` | 同上，跨页 `APPLY` 依赖键规则可用 | 只在有可回查位置的来源启用，未确认的行不自动拼接 |
| `app.rag.evidence.mode` | `OFF`、`BUILD`、`SERVE`，默认 `OFF` | `BUILD` 可构建候选证据，`SERVE` 还要通过读权限和协议协商。生成能力入规格，是否对外服务由运行策略控制 |
| `app.conversation.rag.sentence-citations` | `false` | 逐句模式须搭配现有 `STRICT_CITATION`。新旧消费者先部署兼容读，再开查询、最后开会话。老消费者不接收要求逐句核验的流量 |

`LEGACY` 路径不接受把处理版本字符串手改为 v9 以启用功能。已接管分区的选择来自持久化目录，配置只声明进程能力。即使业务暂不启用逐句回答，受管查询仍做代次、版本和权限核验。单独关闭回答功能不会让已有快照重新解析。

**容量和故障边界**。v8 基线的默认上限包括解析 500 页、200 万字符、10 万结构单元、结果 16 MiB、每文档 2 万片、元数据 16 MiB、准备快照 64 MiB。实际值取部署配置。v9 对字词坐标、表区、候选组合、来源映射、序列化体积逐级限量。不得扩大旧限额掩盖放大问题。每份文档共享 `IngestionModelWork`，远端调用前后核对取消、截止和租约。离线重建受全局和分区配额约束，不能占满在线资源。性能要求和故障门槛见[迁移验收](chunking-v9/MIGRATION.md#观测与放行)。

## 代码依据与演进

下列链接固定在 v8，供实施前比较，不代表 v9 类型已经存在。

| 入口 | 需要保留的行为 |
| --- | --- |
| [文档支持范围](https://github.com/lirji/langchain4j-platform/blob/d03f4e9/docs/对话与检索/知识库文档支持范围.md) · [解析与切片](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/knowledge-service/src/main/java/com/lrj/platform/knowledge/lifecycle) | 隐藏工作表、行列和受影响的公式缓存排除。精确行号、合法字素、代码空白和整文上限继续回归 |
| [准备与恢复](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/knowledge-service/src/main/java/com/lrj/platform/knowledge/ingest/job) · [可靠入库](https://github.com/lirji/langchain4j-platform/blob/d03f4e9/docs/对话与检索/可靠入库接入.md) | 保留任务修订号、快照不可替换、分批写入和最后提交。新工作进程不伪造旧快照缺失的可见性标记 |
| [查询服务](https://github.com/lirji/langchain4j-platform/blob/d03f4e9/knowledge-service/src/main/java/com/lrj/platform/knowledge/KnowledgeQueryService.java) · [协议](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/platform-protocol/src/main/java/com/lrj/platform/protocol/knowledge) | 主查询、限定文档、链接查询、租户及公共库均需测试。v8 `includeContext` 仍为可选字段 |
| [会话服务](https://github.com/lirji/langchain4j-platform/tree/d03f4e9/conversation-service/src/main/java/com/lrj/platform/conversation) · [Ai-Infra 评测](AI_APPLICATION_INTEGRATION.md#检索证据文档定位与性能复查) | 严格流式输出先缓冲，普通对话不使用旧租户答案缓存。现有命中级评测保留，新增范围级评测独立计分 |

执行顺序、计划改动的文件、测试名称、验证命令、交付证据和中断恢复统一见[实施清单](chunking-v9/IMPLEMENTATION.md)。进度只更新 [CODEX_PROGRESS.md](../CODEX_PROGRESS.md)，本设计不记录执行流水。
