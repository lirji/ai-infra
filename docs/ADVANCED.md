# 向量缓存、独立评测与工作节点

> 当前研发工作区使用 [OpenAI 真实模式](OPENAI.md)。下文涉及 mock、模拟副本和两次调用限制的步骤仅适用于独立测试环境或旧版冒烟。真实工作区使用 scripts/verify --live。

## 升级和离线启动

在项目根目录执行 `scripts/nexus build` 和 `scripts/nexus restart`。保留原 PostgreSQL 账本和 .local/events/batches.db，Flyway V8 增加独立试卷及逐题评分。新增的 pgvector/pgvector:pg16 实例使用独立卷 vector_data，只绑定 127.0.0.1:19433。网关建表脚本见 gateway/vector.sql。默认模型为 mock-chat，启动和 scripts/verify 不产生供应商费用。

`scripts/nexus status` 检查两个工作进程与推理策略。前端入口为[在线调试](http://127.0.0.1:19104/#/chat)、[成本分析](http://127.0.0.1:19104/#/cost)和[模型评测](http://127.0.0.1:19104/#/eval)。不要把 .local/env、数据库卷或控制台凭据提交到仓库。

## 向量检索和阈值

第一次运行 `scripts/nexus calibrate` 时需要在当前终端提供 OPENAI_API_KEY。命令只使用 gateway/calibrate.go 中 36 个公开技术问句，一批发送给 [OpenAI Embeddings](https://developers.openai.com/api/reference/resources/embeddings/methods/create)。已缓存全部样本后重复校准无需外发。未校准时普通缓存和推理仍可使用。

1. 采用 [text-embedding-3-small](https://developers.openai.com/api/docs/models/text-embedding-3-small)，输出 512 维，校验模型、维数、向量范数、数量和索引。校准与留出按主题分开，每组三句分别表示原问题、改写和易混淆的不同问题。
2. 在前八组上按 0.001 步长搜索 0.750 至 0.990，要求经过主题检查后零误命中，先最大化命中数再取较高阈值。余下四组只参与验收。至少命中四组校准正例和两组留出正例且留出误命中为零才替换策略。报告同时保留未加主题检查的误命中数量。样本很小，推广前须按业务域另行标注。
3. 在线调试选择单次，开启语义缓存和向量匹配。依次发送“什么是连续批处理？”、“连续批处理是什么？”和“什么是动态批处理？”。首次请求填充缓存，第二条经 pgvector 精确余弦检索复用，第三条主题不同。重复实验用新密钥或等待五分钟。
4. 单条非流式 user 请求可发送 X-Nexus-Cache 为 vector。先查原有内存缓存，再按项目、密钥、渠道、版本、模型、输出限制、主题和嵌入版本隔离检索。仅限短定义问句，否定、数字、额外条件和未识别主题均保守处理。未命中时继续正常推理。命中时 X-Cache-Source 为 memory 或 pgvector，X-Vector-Similarity 表示后者的相似度。近邻不代表语义等价，实时、敏感及个性化场景应保持关闭。
5. 公开样本可离线复用。运行 `NEXUS_EMBEDDINGS=1 scripts/nexus manual openai`、在项目 1 发布受支持的 OpenAI 版本并显式选择 vector 时，未收录的合格问句才会发送到嵌入接口。X-Embedding-Tokens 返回新嵌入用量。对话生成也会计费。结束后恢复模拟版本并执行 `scripts/nexus restart`。

向量回答按 AES-GCM 加密并绑定作用域与输入摘要，向量本身保存在 PostgreSQL，需保护卷。回答有效期五分钟，每分钟清理过期行。项目零专用于校准，每个项目按 UTC 日独立限制 20,000 个嵌入 Token。事务内按输入字节加余量预留，成功以实际用量替换，结果未知保持预留。按每百万 Token 0.02 美元估算，独立于聊天额度与账本。公开样本复用无额外嵌入费，缓存节省为原响应毛估值。网关启动时向量库离线则回退，恢复数据库后执行 restart。指标包括 nexus_vector_hits_total、nexus_vector_errors_total、nexus_embedding_tokens_total。

## 真实独立试卷

仅在隔离的研发工作区运行。以下命令会临时发布 OpenAI 两个版本，发送两次计费请求，结束后回到模拟模式。请先确认当前为全量 mock-chat 且无别的发布操作。

```sh
(
  . scripts/env.sh
  : "${OPENAI_API_KEY:?缺少 OpenAI 凭据}"
  trap 'scripts/nexus restart' EXIT
  scripts/nexus manual openai
  python3 tests/rollout.py --paper
)
```

试卷 infra-holdout-v1 独立于向量校准和选模规则样本。题目及答案在 V8 迁移中冻结，内部接口只下发题目。两个模型各用一次相同的非流式请求，输出上限 32。只接受正常结束、去除首尾空白后恰好 12 位大写 T/F 的答案。逐位比较，每题一分。格式不合格时整卷按零分计，内容标注为无法判分。控制面仅保存格式、逐题判定和请求标识，取账本中的费用与耗时。请求须为最近十分钟项目 1 指定测试密钥发出的成功调用；重复或错误模型配对整体回滚。

在模型评测页选择 infra-holdout-v1。每答对一题费用为单次整卷费用除以答对数，零分或价格缺失时不显示。题目共用上下文，不能当作十二次独立调用；未固定采样随机性，单轮不用于模型排名。已有记录时可在加载 scripts/env.sh 后执行 `(cd nexus-console && node paper-test.mjs)` 检查两个宽度。

## 租约调度与接管

主网关是唯一持久化协调器和模型出口。两个独立工作进程 node-1、node-2 并行拉取不同批次，调用受租约保护的推理接口、解析结果并提交。它们只接收独立派生的 NEXUS_WORKER_TOKEN，不持有项目或供应商密钥。协调器检查授权、配额、计量、重试资格。项目间轮转，每批并发上限一。直接启动网关且未配置工作令牌时兼容原单工作器。

| 阶段 | 失联处理 |
| --- | --- |
| queued | 等待领取，可以取消 |
| leased | 领取已落盘，六秒租约，每两秒续租。到期重排，旧编号失效，尚可取消 |
| running | 出站许可已落盘。到期或主进程重启转 unknown，按原请求编号核账，禁止重发 |
| 终态 | 节点、尝试编号、状态、租约不一致时返回 409，过期提交不覆盖结果 |

默认只在本机启动。其他受信节点可用相同架构的网关二进制运行 `.local/gateway worker 唯一节点名`，单独注入工作令牌，将 NEXUS_COORDINATOR 指向经安全隧道映射的本机地址或受控 HTTPS 入口。内部路径只应在受信网络提供。工作节点能接触响应正文。未部署跨主机网络或协调器高可用，丢失主网关持久卷仍需恢复备份。升级前等待在途批次结束。

`python3 tests/distributed.py` 须先加载 scripts/env.sh，只在隔离的模拟栈执行。它会临时停止两个工作进程、模拟租约丢失和旧节点回写，并在 finally 中恢复。nexus_workers_online 是近六秒活跃节点数，nexus_lease_reclaimed_total 是未出站回收次数。验证时不要并行运行其他推理压测。

## 可选 PostgreSQL 共享调度

默认保留 bbolt。部署具备 V9 迁移的控制面后，在隔离环境对两个网关同时设置 NEXUS_BATCH_STORE=postgres、相同服务和工作令牌、DB_PASSWORD，第二个进程设置 NEXUS_SECONDARY=1。数据库使用现有本机 19432 端口。两个网关分别监听 19102、19109，工作进程通过 NEXUS_COORDINATOR 指定其一，节点名全局唯一。两端本地用量日志仍各自独立，须分别持久化和补报。进程故障后将其工作进程切至存活入口；尚未提供跨主机负载均衡。

轮转行锁覆盖读取、校验和保存，事务上限 1.5 秒，不含模型调用。读取最多 128 批密文，适用当前小规模验证。数据库失败不回落本地队列。切换前停止新提交、排空旧队列并等待幂等保留期结束，备份源库与服务令牌；不自动迁移历史。回退同样需排空共享队列，不能混用两套存储提交相同业务。用 bash tests/shared.sh 在新建的临时库验证两套独立连接池竞争、租约过期、旧提交、回滚、错误令牌和重新连接。
