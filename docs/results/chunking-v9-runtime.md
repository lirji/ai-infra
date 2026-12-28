# Chunking v9 第九批交付与隔离复验

2026-12-28。对应[实施清单](../chunking-v9/IMPLEMENTATION.md)和[演练手册](../chunking-v9/MIGRATION.md)。本批在隔离环境验证受管入库到逐句检索、真实撤权和代次目录往返。生产仍走 v8，切换状态为 **HOLD**。

## 已交付路径

| 环节 | 实现与失败处理 |
| --- | --- |
| PDF 续表与嵌套 | [7c49cf2](https://github.com/lirji/langchain4j-platform/commit/7c49cf2) 支持单个描述格内的一层闭合子网格，保留父行身份和子格坐标。无框线续表要求已批编号、表头、续表标志、列起点偏移不超过页宽 0.5% 和行序连续。缺证据退回原页。任意嵌套、扫描件和自由排版不在承诺范围内 |
| 审批与受理 | [baff241](https://github.com/lirji/langchain4j-platform/commit/baff241) 引入独立管理入口。策略变更至 `table-policy/5`，需重新生成、审批摘要和新建代次。SQL 写入前登记保留，同键重试复核原请求。未决保留阻止排空 |
| 异步发布 | 使用已批准模板、原件摘要和代次规格。持久化已绑定快照及证据根，派生写入剥离根引用。向量、ES、授权成功才进入文档登记。ES 要求逐项 ID 与状态匹配并等待刷新。证据投影、增量、保留消耗和回执在同一目录脚本提交，校验任务栅栏、审批和 Redis 时间 |
| 查询与撤权 | [c0b0898](https://github.com/lirji/langchain4j-platform/commit/c0b0898) 只展开同租户、同版本、同制品的私有命中。每次复核都检查读视图、文档登记和实时权限。无可用证据返回 422，过期回执返回 409，不回退为普通生成 |
| 会话 | [9235421](https://github.com/lirji/langchain4j-platform/commit/9235421) 与 [1993619](https://github.com/lirji/langchain4j-platform/commit/1993619) 支持严格摘录。模型仅选择条目，服务端渲染原文和位置。流式发送正文、引用和完成事件前分别复核。断连或超时后即使下游吞掉中断也禁止迟到正文。无法保证远端供应商立即停止计费 |
| 迁移 | [b47b4d0](https://github.com/lirji/langchain4j-platform/commit/b47b4d0) 对照独立基线、增量、墓碑、Redis 文档全集和目标制品，核对有效期、读权限检查回调和构建计数。盘点单次最多 10 万个文档和 10 万条增量。超界或有差异拒绝生成验收凭据 |

## 复验方法

在平台仓库执行。需要 Java 21、Maven、Python 3、Docker、OpenSSL、curl，及相邻 auth-platform 仓库已构建的授权服务 JAR 和 schema。可通过 `V9_AUTH_ROOT` 指向该仓库。脚本只使用本机已有镜像，创建临时容器和随机回环端口。先确认有 `mysql:8.4`、`redis:7-alpine`、`quay.io/minio/minio:latest`、`authzed/spicedb:v1.56.2`、`qdrant/qdrant:v1.19.2`、`dev-infra/lc4j-elasticsearch:8.15.3-smartcn`。不读取生产连接信息。

```bash
bash deploy/test-v9-migration.sh --stores-only
bash deploy/test-v9-migration.sh
mvn -B -pl knowledge-service,conversation-service -am test
```

第一条是快速定位命令。第二条含存储专项、Redis AOF 重启、MinIO 回读、会话和故障证据检查。完整演练后在 Ai-Infra 目录复核实际导出，调整平台路径以匹配检出位置。

```bash
target=../LLM/langchain4j-platform/knowledge-service/target
python3 -B tests/chunking_v9_migration.py "$target/v9-roundtrip.json"
python3 -B tests/chunking_v9_templates.py "$target/v9-template-pin.json"
bash scripts/ci
```

[独立核对程序](../../tests/chunking_v9_migration.py)从手册重建六个视图和七条增量，覆盖跨租户、错代、缺号、乱序、错误墓碑和旧版本复活。无参数运行仅做自身负例检查。平台 `knowledge-service/target/v9-migration.json` 记录本轮实际运行的测试方法。过期、重复、缺失、失败或跳过的必需用例均不计入通过。

## 回归结果

平台 b47b4d0 的干净归档通过知识服务专项 158 项和会话专项 8 项，均无跳过。Ai-Infra b5a89e9 的八组独立核对均通过，包含 8 种错误往返和 12 种错误模板绑定。常规 Maven 反应堆统计含依赖模块，共发现 1,160 项，执行 1,123 项，跳过 37 项环境或配置相关测试，失败和错误均为 0。专项和常规套件有重叠，不能相加。Ai-Infra 的 `scripts/ci` 通过。

## 故障证据与边界

| 手册项 | 本轮可复现的行为 |
| --- | --- |
| F01、F02 | 保留未释放时拒绝排空，原请求可重试。MySQL 插入失败回滚，去重重放不重复推进。对象写后失租不得绑定，损坏快照、同维不同模型不得重放 |
| F03、F04 | 分批写失败后按稳定 ID 重放，损坏证据根、孤立清单项和缺件阻止验收。真实 ES 同批一项成功、一项失败，按相同主键重放后再注册，Qdrant 也重放同一组 ID。图谱未启用 |
| F05、F06 | 本机授权服务和 SpiceDB 真实授予及撤销，未授权无正文，旧回执拒绝。模拟失租、恢复者接管、审批撤销和过期提交 |
| F07、F08 | 先完成 102 时水位保持 100，补 101 后到 102。重复基线与重复增量幂等，缺号失败。子 JVM 在切换成功后以 71 退出，父进程用同一键恢复回执，竞争操作被拒绝 |
| F09、F10 | 跨代和停读拒绝旧回执，SSE 逐帧复核和超时取消。版本 GC 回滚窗口和单目标清理失败用既有测试验证，受管实例关闭旧 GC |
| F11、F12 | 目标缺 d4、权限检查失败、窗口过期均阻断。真实 Redis DUMP/RESTORE 恢复水位 106 到另一目录，因权威记录含 107 删除而拒绝激活 |
| F13、F14 | 任务并发配额、冷热租户公平和持久退避。管理实例隐藏业务接口，工作进程无业务 HTTP，旧同步写禁用，旧纪元写失效 |

目录演练从 A 分区 G0、纪元 7、水位 100 出发。103 正切到 G1、纪元 8，106 首次回切缺件，补齐后 107 再删除 d4，旧批准失效。重新对账后回到 G0、纪元 9，只剩 d1/v3。B 和公共分区保留同 ID 的独立内容。另一次[真实存储往返](https://github.com/lirji/langchain4j-platform/commit/fb9affb)使用项目内置 64 维哈希向量。用同一篇原文和已绑定快照重建第二套 Qdrant 集合、ES 索引及 MinIO 证据根。G1 → G2 → G1 后纪元从 1 增到 3，业务序号仍为 1，MySQL 任务修订不变。未激活的物理索引即使命中同一段文字也不返回正文。回切后，原 G1 和 G2 的旧回执都返回 409，新回执在真实撤权后立即失效。

排错过程中，超长 ES ID 导致整批 400，改用超长 keyword 后确认同一批只有一项可查。首次切换时旧回执误报 503，现将已确认的视图变更映射为 409，保留依赖异常的 503。会话使用测试模型和 HTTP 客户端替身。双代测试由测试程序选择不同物理客户端，不能证明运行中自动调度、真实模型回答质量或生产灾备 RTO。

## 隔离配置和调用

各角色使用独立测试资源。启用任一知识服务 v9 开关时，要求 `app.rag.runtime.production=false`、`app.rag.runtime.legacy-write-enabled=false`、`app.rag.registry.store=redis`，关闭图谱与旧版本 GC。使用小写角色名称。分区、前缀和导入类型由服务端固定。不要在已有业务命名空间执行首次建代。

1. 仅在专用 combined 管理实例设 `app.rag.v9.admin-enabled=true`，关闭 `app.rag.v9.enabled`。配置 `app.rag.v9.partition`、`source-type`、`prefix` 和独立 `admin-token`。内部 POST `/internal/knowledge/evidence/templates` 需要身份、`X-Evidence-Admin`、`ingest` 和对应的 `v9.template.submit/review/read/revoke/bootstrap` 单项权限。作者不得自审。普通文档用空策略，工作表与 PDF 规则不能混用。
2. 先提交下列第一条请求。另一主体核对摘要后用第二条审批。将受信制品清单写入 `app.rag.v9.artifacts`，管理实例与 worker 要使用相同解析、切分配置。清单字段见平台 `GenerationSpec.Artifacts`，包括 parser、ocrEngine、languages、rules、templates、enrichment、sinks 的 64 位十六进制摘要及完整 space 对象。templates 必须等于审批摘要。停写并确认分区为空后，用第三条首次建代。禁止用示例摘要代替真实制品。
3. 业务实例只启用 `app.rag.v9.enabled=true`。ingest-api 与 ingest-worker 使用一致的分区、Redis 前缀、JDBC 任务库、S3 原件仓。worker 还需相同 source-type、制品清单、`app.rag.v9.bucket`、强制授权以及 ES 的 enabled、index-enabled、fail-fast 全部开启。通过已有 `/rag/ingestions` 提交。query 角色使用相同 bucket 和独立只读 `app.rag.v9.reader.endpoint/region/access-key/secret-key`，IAM 为 ENFORCE。
4. 会话端设置 `app.conversation.rag.enabled=true`、`app.conversation.rag.v9.enabled=true` 和 `app.conversation.rag.knowledge-base-url`，仅允许 HTTPS 或本机回环 HTTP。两侧的 `app.conversation.rag.v9.service-token` 与 `app.rag.v9.service-token` 相同，通过秘密管理注入，和管理令牌分离。内部 query、verify 接口需要用户身份、chat 权限和 `X-Evidence-Service`。未添加公共管理路由。

```json
{"operation":"SUBMIT","revision":1,"definition":{"sheets":[],"pdf":[]}}
```
```json
{"operation":"REVIEW","revision":1,"digest":"<提交返回的摘要>","decision":"APPROVE"}
```
```json
{"operation":"BOOTSTRAP","revision":1,"digest":"<提交返回的摘要>"}
```

普通 `POST /chat` 和 `POST /chat/stream` 使用下列请求。省略模式或传 OFF 时保持既有行为。

```json
{"message":"退货期限是多久？","evidenceMode":"SENTENCE_V1"}
```

## 放行前仍需的证据

- 文档登记与证据目录是两次提交。中间失败时严格引用拒绝未登记制品，原任务重试补齐。不能把普通 v8 查询当作严格发布屏障。SQL 结果未知或永久失败的保留需按请求键核实，禁止超时自动清除。
- 故障矩阵覆盖具体组件场景。自动跨代路由、大批量后台重建、图谱隔离、跨代 GC、旧进程完全隔离、跨库完整备份恢复、正式流量切换未签收。生产配置拒绝启用当前实验路径。
- 本地 Qdrant 客户端 1.17.0 对服务端 1.19.2 给出次版本兼容告警，Flyway 对 MySQL 8.4 给出超出已验证版本的告警。需在一致的目标版本上复测。
- 企业脱敏样本、真实模型与目标硬件仍待提供。不得据合成文本、哈希向量或本机时延设定生产阈值。
