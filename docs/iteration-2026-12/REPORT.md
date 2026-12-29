# NexusAI 全项目迭代报告

2026-12-29 · 第一版提案 · 审查基线 [Ai-Infra e0933a0](https://github.com/lirji/ai-infra/tree/e0933a00ae8cea7491e0a6e9142aa2661dcd9516)

[实施进度与验证边界](../../CODEX_PROGRESS.md) · [已实现功能的使用说明](../RUNBOOK.md#2026-年-12-月迭代的兼容顺序)

[实施顺序与人日](IMPLEMENTATION.md) · [接口、数据与故障设计](DESIGN.md) · [可复现实验](REPRO.md) · [文档索引](../README.md)

执行时按 [7bfa1fa 后的六项实施顺序](IMPLEMENTATION.md#next)、[工程设计](DESIGN.md#next-design)及[新增实验](REPRO.md#next-checks)继续。下文保留 e0933a0 当时的发现和排序。

## 下一轮先做什么

**先把发布依据做可靠，再用同一套证据判断 AI 升级值不值得。** 保持现有 v8 默认路径和 v9 生产 HOLD。首批同时处理未登记文档的可见性、测试启动模式冲突、环境与账务可核验性、巡检基线漂移。最快能独立交付的是巡检修正和中文客户端契约。最有业务价值的首个 AI 试点是售后政策问答，要求答案能指出依据，证据不足时能追问或拒答，并能核算每个已解决问题的费用。

| 本轮要做的决定 | 影响判断的证据 | 建议 |
| --- | --- | --- |
| v9 能否接管正式知识读取 | 关系写入后调岗，未登记对象仍有三条关系，两个测试主体保留底层 view。正式入口的正文读取尚无同批实测 | 先做 I01。旧会话、缓存、分享和后台重试一起验收 |
| 能否据现有巡检判断性能稳定 | 复现实验中同清单 P95 由 100 逐步升至 410 ms，前四轮均为 SANDBOX。线上放量另有门禁 | I04 同时比较冻结基线和上一轮，保留所有退化原因 |
| 是否应该先换更便宜的模型 | 4 个合成任务中，每任务费用从 0.010 降至 0.006 美元，每个已解决任务反从 0.010 升至 0.012 美元 | I07 先接业务结果，再用 I08、I09 做同题对照。暂不承诺节省比例 |
| 能否用当前环境验收高可用 | 本机快照只通过 15 项中的 3 项，Docker 备用数据库及入口容器处于退出状态。原授权窗口在第 32 轮中断 | 先确认本次需要运行的拓扑，补连续观察与恢复演练。不能推断生产故障率 |
| 是否需要新建平台 | 已有双网关、控制面、评测、发票、工作台、独立授权和 Agent 工具治理 | 复用现有服务与数据库。先测量，暂缓全量换栈、独立模型路由服务和扩大 GPU 集群 |

## 审查范围和证据边界

清点该提交的 836 个跟踪文件，按入口、持久化、异步消费者、异常返回和测试交叉抽查关键链路。覆盖 54 个控制面迁移文件、34 个 Go 测试文件、48 个 TSX 源文件所在模块，以及脚本、部署、监控和项目技能。数量用于界定范围，未逐行审计每个文件。管理面、推理面、业务应用、授权服务分别判断。

- **本次复验**包括只读诊断、历史导出复算、临时 Go 网关、内存替身和合成费用对照。样本、命令、期望与局限见[实验附录](REPRO.md)。本机观察只代表该时点。
- **历史结果**按原记录引用。跨仓接口取 [Java 平台 6355087](https://github.com/lirji/langchain4j-platform/tree/6355087b7a434f2f34ea3bed407276591475f591)、[授权 48bbdc1](https://github.com/lirji/auth-platform/tree/48bbdc127e2ec00fba5fd75e2d024f6198c1d5a5) 和 [AgentScope d033cee](https://github.com/lirji/platform-agentscope/tree/d033ceea138f5665799b9a71133ab39d1d91bc8e) 对照。授权按联验提交读取，AgentScope 仅核对工具与回执实现。三者未在本次重新部署联测。
- **拟议项**的估算、阈值、接口和开关均待验证。未使用企业原件、真实模型配额或目标 GPU，未改权、核销、切流或恢复服务。现行发布依据仍是[联动契约](../AI_APPLICATION_INTEGRATION.md)、[v9 验收矩阵](../chunking-v9/READINESS_DESIGN.md#验收矩阵)及其实际证据。

## 逐项发现

P0 阻断相应范围的验收或可能引入非预期费用。P1 直接改善开发、交付或业务效果。P2 需要前置数据证明有收益。每项编号贯穿三份文档。

| 编号 | 优先级与现状 | 影响和下一步 |
| --- | --- | --- |
| [I01 知识发布与组织授权](DESIGN.md#i01) | **P0** [调岗联验](../results/chunking-v9-integration.md)已阻止普通重试，向量写后仍有物理数据，关系写后仍有旧授权。[复核脚本](../../scripts/v9_integration.py)能核九条路径的观测 | 底层允许不能推出业务入口已泄露。先证明每条路径拒绝未发布版本，再做关系写入回执、合法并发授权保护和接管核销 |
| [I02 启动模式与核账](DESIGN.md#i02) | **P0** [启动分支](../../scripts/nexus#L18-L24)里已有真实配置标记可覆盖测试意图。[诊断](../../scripts/doctor.py)当次无法验证预算归属。单读[本机账务快照](../../scripts/billing_alerts.py)有 6 组缺票、7 笔未决 | 测试环境可能误走真实模式。先让冲突在任何副作用前失败。区分账单来源、估算、已确认和未知，未确认不得认定已节省 |
| [I03 身份、容量与可用性](DESIGN.md#i03) | **P0** [Edge 独立连接池](../../edge/src/main/java/ai/nexus/Edge.java)、[身份限流](../../edge/src/main/java/ai/nexus/IdentityProbe.java)和[多标签退避](../../nexus-console/SessionPolling.ts)已存在。历史隔离短测成功，真实长期窗口仍失败 | 确认应运行的拓扑，区分依赖停止、排队、控制面、中央身份与采集缺失。保留拒绝语义，按单变量复测 |
| [I04 巡检累积退化](DESIGN.md#i04) | **P0** [business-watch](../../scripts/business-watch#L107-L154)用最近成功值更新比较基线，多项异常逐次覆盖 reason。[五轮实验](REPRO.md#e2)确认可累积变慢 | 早期预警可能漏报，排查时只看到最后一项。增加冻结参照、多原因和独立可比性检查，保留断连恢复语义 |
| [I05 协议与依赖兼容](DESIGN.md#i05) | **P1** [OpenAPI](../openapi.yaml)声明 user 长度 128，[Go](../../gateway/business.go)按字节限制。[实验](REPRO.md#e3)中 43 个汉字被拒。全套检查的 Python 声明也与 UTC 导入不一致 | SDK 本地校验成功后仍可能收到 400。优先明确实际限制，按运行模式做契约测试，分批验证驱动和模型适配器 |
| [I06 推理决策与联合发布](DESIGN.md#i06) | **P1** [决策写入](../../gateway/platform.go#L243-L268)超时只计数，[V54](../../control/src/main/resources/db/migration/V54__linked_evidence.sql)要求逐笔可查。[联合发布](../../scripts/business_publish.py)限直接稳定切换 | 用量落账仍可能缺发布证明。做可恢复的决策凭据、按候选解释的只读预检和可核对的灰度晋级记录 |
| [I07 业务结果与成本](DESIGN.md#i07) | **P1** [operations](../../scripts/business_operations.py)按任务计均价，[核账](../../scripts/business_ledger.py)要求成功，已有[离线成本工具](../../scripts/skills/business.py#L303-L344)可计未解决费用 | 单次生成成功和用户问题解决是不同事件。以独立工单结论关联原调用、重试和未决费用，缺样时禁止比较 |
| [I08 证据充分性与自适应检索](DESIGN.md#i08) | **P1** 已有[多档召回](../../scripts/business_gate.py#L168-L200)、[逐句证据](../results/chunking-v9-stream.md)、[双人标注与盲测导入](../../scripts/v9_annotation_import.py)。[五道客服题](../../scripts/business_gate.py#L80-L96)和参数化回归覆盖有限 | 区分没找到、证据不全和答案推错。优先复核例外、有效期、金额和否定词，最多补检一次，按正确解答率与误拒率决定是否保留 |
| [I09 质量约束下的模型路由](DESIGN.md#i09) | **P2** [classify 与 plan](../../gateway/platform.go#L103-L189)已有类别规则、分差、证据缺失回退和影子模式。[显式型号](../../gateway/business.go)不允许自动换模 | 先量可路由流量占比。若试点全部固定型号，学习路由收益上限为零。只在获准别名和成对数据足够时训练轻量模型 |
| [I10 Agent 工具可靠性](DESIGN.md#i10) | **P1** [Go](../../gateway/business.go)校验工具消息配对，[AgentScope](https://github.com/lirji/platform-agentscope/blob/d033ceea138f5665799b9a71133ab39d1d91bc8e/src/agentscope_platform/infrastructure/agentscope/governed_tools.py)已有确认、幂等与退款查单。本仓联验以模拟回执、只读查询和禁止写入为主 | 先用隔离订单、重复事件和丢响应验证最终业务状态。提供工具执行凭据与复盘入口。保留领域服务唯一写权 |
| [I11 容量、数据与灾备](DESIGN.md#i11) | **P0 生产验收，分期实施** [扩缩容](../../cluster/controller.py)限开发集群，[GPU 比较器](../../runtime/compare_gpu.py)已有同条件约束。[历史冷恢复](../results/chunking-v9-physical.md)和[单机分析](../../scripts/analytics.py)各有适用范围 | 区分机内接管、异地整套恢复和目标 GPU 实验。先量混合负载与恢复水位，再决定是否扩资源 |
| [I12 图文混合检索](DESIGN.md#i12) | **P2** 已有[视觉专用入口](../../gateway/capabilities.go)、[表格与跨页证据](../results/chunking-v9-spans.md)及外仓图片搜索。尚缺正式原件中纯视觉遗漏比例 | 针对扫描件、流程图做页级检索对照。只在文本方案确实漏答且页码与区域可核验时继续 |

## 四条应保留的架构边界

1. **推理请求只发一次。** [入口](../../gateway/ingress.go) → [校验与排队](../../gateway/pipeline.go) → [请求占位](../../gateway/guard.go) → [持久状态](../../gateway/lifecycle.go) → [回执队列](../../gateway/receipts.go) → [结算](../../control/src/main/java/ai/nexus/SettlementService.java)。用 request ID 核对终态。缓存命中、拒绝和未知单列。保留[调度器](../../gateway/scheduler.go)对重放条件、版本和单次回收的限制。决策补录只重投元数据。
2. **发布由服务端判定。** [控制台历史](../../nexus-console/BusinessHistory.tsx)取项目最近 30 条中的分模式首条提示，后端 [Store](../../control/src/main/resources/mapper/Store.xml#L167-L189) 和 [DeploymentService](../../control/src/main/java/ai/nexus/DeploymentService.java)按目标部署和版本事务复核。其他候选的最新结果、界面绿色标签或本地文件都不能批准本次发布。SANDBOX、LIVE、v9 分区验收分别保留。
3. **知识可见性由知识服务和授权服务共同约束。** [Java 查询](https://github.com/lirji/langchain4j-platform/blob/6355087b7a434f2f34ea3bed407276591475f591/knowledge-service/src/main/java/com/lrj/platform/knowledge/KnowledgeQueryService.java#L480-L505)已有已提交版本与权限过滤。[逐句读取](https://github.com/lirji/langchain4j-platform/blob/6355087b7a434f2f34ea3bed407276591475f591/knowledge-service/src/main/java/com/lrj/platform/knowledge/generation/VerifiedEvidenceQuery.java#L94-L114)还校验目录和主体。[分享服务](https://github.com/lirji/langchain4j-platform/blob/6355087b7a434f2f34ea3bed407276591475f591/knowledge-service/src/main/java/com/lrj/platform/knowledge/authz/KnowledgeAccessApplicationService.java#L35-L51)检查 share 和资源身份，该方法内未见同等版本联查。需验证实际装配、上游限制和同键新版本。Ai-Infra 管证据，不直接改外仓关系或登记。
4. **保留现有运行栈。** [JDK 21、Boot 3.5.16、Cloud 2025.0.3](../../pom.xml)、[MyBatis-Plus 3.5.17](../../control/pom.xml)、[Go 1.27.5](../../gateway/go.mod)、[React 与 Vite](../../nexus-console/package.json)、PostgreSQL、可选 Redis 和 pgvector 各有明确职责。先修运行契约、兼容测试和观测。暂不新增队列、工作流引擎、通用 Agent 平台或第二个账本。

## 五项已有能力如何升级

| 模块 | 现有依据 | 具体取舍 |
| --- | --- | --- |
| 控制台加载和权限 | [构建回归](../../tests/console_build.py)本次量得入口 gzip 260126 字节，占上限约 98.2%。[架构检查](../../tests/architecture.py)限制工作区等入口大小 | I05、I06 新增模块按页加载。先拆候选解释和账务明细，保留权限变化时取消请求和清除缓存。禁止抬高体积上限代替优化 |
| 语义缓存与上下文 | [流水线](../../gateway/pipeline.go)限定单轮、非流式等条件，[缓存策略](../../gateway/cache_policy.go)已有污染筛查。[记忆](../../gateway/memory.go)按密钥或会话作用域读取 | I08 不把受权知识正文放进通用问答缓存。先测相似问法中的金额、否定、时效误命中率。共享项目密钥不能单独证明终端用户身份 |
| 任务与消息 | [批次持久化](../../gateway/scheduler.go)将密文和调度索引同事务提交，[事件桥](../../deploy/bus/bridge.py)连接独立投递通道 | I06、I11 分别度量回执、事件和推理批次的积压。验证慢租户、重复消费和确认后断连。保留现有组件，达到容量边界再扩 |
| 账务增长 | [隔离账本测试](../../tests/ledger.py)覆盖迟到和投影核对，[分析快照](../../scripts/analytics.py)有 25 万行保护 | I07、I11 先暴露处理水位与旧报告，再按天回补，禁止直接把快照作为计费来源 |
| 智能运维 | [近期诊断](../../scripts/recent.py)、[本地简报](../../scripts/ops_local.py)与[追踪工具](../../scripts/skills/engineering.py)能提供结构化依据 | I03 先由确定性检查归类，再可选让隔离模型生成带观测编号的故障摘要。对照人工复盘统计定位耗时、无依据断言和误建议，严禁模型直接重启、解封或切预算 |

## AI 投入顺序

| 顺序 | 业务试点 | 最小对照 | 继续投入的条件 |
| --- | --- | --- | --- |
| 1 | 售后规则问答。能否退货，哪些例外，依据在哪一页 | 保持模型固定，对比现有检索、补检、补检加充分性判断 | 关键事实、引用和权限无退化，正确解决增加且误拒与成本可接受 |
| 2 | Agent 查单及申请状态 | 保持同一初始订单状态，比较多轮执行后领域回执和用户所见 | 重复执行、误写、无权读取为零，多轮一致性达标 |
| 3 | 低风险常见问题分流 | 现有规则、固定强模型、学习路由在同一题单重算 | 存在可路由份额，盲测质量不退化，每解决成本可证下降 |
| 4 | 扫描件或流程图问答 | 文本与 OCR 基线、图文页候选、图文页加区域核对 | 缺口来自版面信息，单位新增正确答案成本在预算内 |

直接接入所有 MCP 工具、全库图谱重建、在线自动试错、端到端微调和自主切流暂缓。先用[现有 11 个技能](../AGENT_SKILLS.md)的只读输出筛出高频错误，再判断是否有足够的授权样本、可比较基线和回退能力。若主要错误来自权限、缺文档或标注冲突，先修数据和流程。

## 怎样使用这套提案

项目负责人可先排 [I01–I05 与 I11 的首批工作](IMPLEMENTATION.md#first)。工程团队按[详细设计](DESIGN.md)拆分提供方、调用方和测试变更。复核人员可先运行[实验附录](REPRO.md)的合成用例。任何新目标都不能放宽现有门禁，代码合并、现场验收与生产批准分别记录。
