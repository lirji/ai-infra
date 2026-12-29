# 上下文、路由、模型实验和算力调度

[实施计划](IMPLEMENTATION.md) · [共享契约](CORE.md#shared) · [独立评测](QUALITY.md#a06) · [验收](ACCEPTANCE.md)

本篇设计约束所有实验使用同一业务任务和质量口径。先复算已经发生的调用，下一步才是无实际改派的影子建议。只有同题可比较、授权明确、预算已核准的试验可以新增模型调用。实验退出保留已发生费用。拟增管理路径均相对项目根路径。

<a id="a07"></a>
## 1. A07 动态上下文决策

**入口位置。** 应用侧增加 `ContextPlanner` 持有事实、用途、权限和任务预算。Go 复用 [prepare](../../gateway/pipeline.go#L116)、[window](../../gateway/context_window.go)、[adaptiveContext](../../gateway/adaptive_context.go#L142) 的输入保护。优先实现离线评估器，再在获准应用侧接入。每次请求只允许一层裁剪或摘要。私有记忆用 [A11](APPLICATIONS.md#a11)，沿用既有结构化请求限制。保留客户端选择 off、window、auto 的行为，不增加默认摘要费用。

**输入。** `taskRef,stepRef,subjectScope,authRevision,policyRevision,modelLimit,hardBytes,deadline,outputReserve,requiredBlocks,historyPairs,summaryRef?,recallRefs,rateRevision,remainingNano`。块含 `type,ref,tokens,bytes,sensitivity,expiresAt,dependsOn,required`。来源不可信的内容不能提升为系统指令。输出 `strategy,keptRefs,droppedCounts,beforeTokens,afterTokens,expectedCostRange,reasonCodes,planDigest`，控制面不接收原文。

1. **先验权和固定内容。** 保留系统约束、当前问题、未结工具调用对、必要条件、金额单位、日期与关键证据和输出余量。预算取模型上限、项目限制、请求硬限及业务任务剩余预算交集。必需块已超限则返回可解释的不足，不静默截断。每个候选按目标模型分词和实际序列化字节再次核对。
2. **组候选。** FULL 直接输入，WINDOW 去除完整的低价值旧轮次，SUMMARY 只合并明确可压缩的旧历史，RECALL 从同主体同用途已确认记忆取相关条目。仅对有权且未过期的相同前缀、版本和依赖复用。证据引用与原文保持绑定，工具对不可拆分。使用检索或摘要须把额外延迟和调用费用计入预算。
3. **成本判断。** 在质量可接受的候选中比较预计总费用。直接输入每次费用 F，摘要建立一次 B，首次压缩后回答 C，后续复用 R。预计总回答次数 n 时比较 `n×F` 和 `B+C+(n−1)×R`，含后续更新另加增量。F≤R 时复用没有单轮优势。n 从相同应用、任务类别和历史轮次的已结束会话估计，按前缀实际存续计算。样本不足只比较单次，明确区分“为了装入窗口”与“预计省钱”。[历史实验](REPRO.md#context)的 2 次和 10 次不能写成固定阈值。
4. **执行。** 摘要前保存父操作与子请求映射，按独立请求键预留费用。提交后读回实际用量，复核授权快照、输入摘要及会话版本，冲突时停用结果，既有调用照常核账。摘要未知不得发第二次摘要，继续原任务须能独立证明剩余预算和权限。禁止将共享密钥上的记忆混入私人会话。
5. **验证。** 拟增 `context_observation(request_id,step_ref,strategy,policy_revision,plan_digest,original_tokens,final_tokens,extra_nano?,reused,reason_code)`，U(request_id)。`GET /context-experiments/{id}` 按轮次、前缀复用次数和缓存分层，展示净费用、事实保留率、例外丢失、P95 和错误拒绝。固定模型比较原文、现有窗口、摘要和新策略。关键约束漏一条即停。新增策略不省费且无可验证的长输入覆盖收益则撤回。

<a id="a14"></a>
## 2. A14 多目标模型路由

### 先确定可优化范围

[固定型号](../../gateway/business.go#L223)不可与 auto 混用。[当前规则](../../gateway/platform.go) 与 [影子评分](../../gateway/router_pilot.go) 已明确分离，后者只增加计数。现有 [离线训练器](../../scripts/router_pilot.py) 输出 SHADOW_ONLY 制品。新增能力应先回答“为何大量请求不能路由”。

1. 在 `routeRequest` 旁记录资格漏斗，包含全部请求、允许 auto 的别名、获准模型对及灰度桶、非工具非结构化非流式、风险允许、上下文和能力兼容、有价格、有质量证据和未过期制品。每条仅计首个排除原因，另保留可并存的诊断原因。未知费用单列。不得因观察试验调用第二个模型。
2. 按相同时间、租户项目和模型对报 `eligible / total`、可路由已计价费用占比、未计价请求数、同题强弱费用正差之和。未配对样本不推算上限。覆盖为零直接停止训练，固定型号仍按原配置。
3. 先执行硬过滤，再用质量下界、成本和实测时延排序。冻结 `最低质量、首字和总时延上限、任务预算、部署允许列表、数据外发范围`。候选全部排除则维持原合规决策或拒绝，无权绕过拒绝。剩余候选按预计任务费用从低到高，再按队列和首字延迟、稳定版本顺序打破平局。模型选择与副本调度分层。固定型号、敏感写入和未知风险不参与学习改派。

### 建模、上架和停用

- 保留当前分类、长度和轮次的逻辑回归为首个对照。标签由独立业务评审确定，记录强对弱错、双错、关键字段错和拒答。校准分箱不等于已校准概率。需要新特征或树模型时另设 featureVersion 和验证器，先比较分层校准误差与收益。不得使用答案、身份、事后费用或最终时延作在线特征。
- 同题成对，训练、校准和留出按时间排序且题族不交叉。阈值在盲测前冻结。比较固定强模型、现有规则、学习建议三组。Java 控制面增加 `router_trial(id,evidence_run,pair_digest,feature_version,cutoff,threshold,artifact_digest,expires_at,state)` 和 `routing_slice(trial_id,period,category,reason,total,priced,estimated_nano)`。固定主键按试验、时间、类别、原因去重。`GET /router-trials/{id}` 在 `/lab-routing` 展示覆盖和每个资格损失原因。
- Go 按项目、模型对、特征版本、来源、有效期、权重范围随策略快照装载。先离线验证 Go/Python 特征与边界分数一致，再开影子。过期、未知类别和两节点策略不一致时停用建议。首版不改变 `plan`。只有后续单独获批版本才允许在原候选桶内改派，上游出站后不重发。
- 沿用 [I09](../iteration-2026-12/DESIGN.md#i09) 的建议准入线，低风险准确率差的 95% 区间下界 ≥−1 个百分点、关键题全对、每解决费用下降 ≥10%、P95 ≤原 1.10 倍。正式发布的得分不降等条件另行保留。关停时卸载候选建议，回到原规则，核对费用和双节点快照。

<a id="a18"></a>
## 3. A18 多模型协作

在 eval-service 及 AgentScope 增可选的 `VerificationPlan`。先选择“金额与引用齐全的答复”一类低风险任务。结构或算术可直接判断时首选确定性校验。输入 `generatorRef,verifierRef,rulesRef,allowedFacts,deadline,totalBudget,maxCorrections`，输出 `claimRef,verdict,evidenceRefs,reasonCode`。验证器不得看到金标、身份凭据、其他用户上下文或超出自身权限的来源。逐模型核对数据去向。

- 实验臂 A 单模型，B 单模型加规则，C 生成加独立验证，D 在 C 后最多修正一次。冻结问题、证据、初始工具状态和计费。验证器只允许支持、矛盾、缺依据。修正后必须再次验证，最坏 2 次生成与 2 次验证，另计检索费。预算不足不启动 D。
- 分支争议、验证超时或最后仍无依据则转人工或保守拒答。禁止将多个答复的多数意见当作证据，禁止任一影子分支执行写工具。每个调用都在 A01 单列，结果未知独立核账。
- `collaboration_run(task_id,plan_revision,arm,claim_set_digest,validator_revision,final_state,job_id)`、`claim_check(run_id,claim_ref,round,verdict,evidence_ref?,request_ref?)`，按运行、主张和轮次唯一。`GET /experiments/{id}/claims` 返回脱敏裁决链。比较误接受、误拒绝、纠正成功、新增错误和每新增正确答案代价。以 B 为成本基准，关键错误、净收益非正或超过时限均停止。

<a id="a15"></a>
## 4. A15 GPU、混合负载与调度

现有 [gpu_lab](../../runtime/gpu_lab.py) 支持规划、服务和测量，[compare_gpu](../../runtime/compare_gpu.py) 比较同制品、同拓扑的 vLLM 和 SGLang。[开发协调器](../../cluster/controller.py) 固定实验命名空间与模拟引擎。S10 增加测量与可比性检查，R3 再做真实硬件实验，不把模拟吞吐折算成 GPU 结论。

### 测量及数据契约

1. 冻结模型权重及分词器摘要、许可证、引擎镜像与启动参数、设备型号/数目/显存/驱动、并行规模、精度、KV 容量、数据和到达序列。预热单列。输入取短对话、长检索、多轮共享前缀、批处理四组，冷/热分组，按同一随机种子重放。建议每档三次独立启动、每次至少 100 条有效计时，另列所有拒绝和超时。先小档，达停止线即停。原比较器每侧至少 12 条和 95% 正确等门槛继续保留，不能代替业务验收。
2. 拟增 `runtime/experiment_matrix.py`，保留原比较器的严格默认行为，新增单因素矩阵只允许登记的差异字段。量化权重与原版权重不同，另做同源变体试验，记录父模型和校准集。`engine_experiment(id,artifact_ref,hardware_digest,dataset_digest,config_digest,factor,baseline_ref,run_ref,quality_ref)`，U(run_ref)。`engine_sample(run_ref,ordinal,lane,status,queue_us?,first_us?,last_token_us?,total_us?,tokens?,peak_vram?,kv_ratio?,correct?)`，U(run_ref,ordinal)。原始指标留在获准实验区。
3. TTFT 从发送到首个非空内容，TPOT 用 `(最后生成 Token 时刻−首个 Token 时刻)/(生成 Token 数−1)`，不足两个或缺真实逐 Token 计时则空。SSE 帧可能含多 Token，只有帧时间时另报近似值。端到端延迟包含排队和结束。吞吐按同一测量窗累计输出 Token / 秒。有效吞吐按正确且满足 TTFT、总时延和 TPOT 目标的请求数 / 秒，同时公布失败率、P95、P99、最差租户、显存峰值、KV 淘汰和功耗采集覆盖。
4. 每百万输出 Token 成本 = 同窗硬件、能源及约定运营成本之和 × 10⁶ / 有效输出 Token。按租用或自建选互斥计价口径，预热、空闲与失败费用另列。缺单价或分母为零不显示收益。`GET /engine-experiments/{id}/comparison` 供 `/cluster` 和 `/lab` 按试验条件比较。不可比时列差异字段，不输出排名。

| 试验 | 改动与保持项 | 拒绝条件 |
|---|---|---|
| 连续批处理 | 固定请求序列和权重，单改每轮最大 Token 或并发序列数 | 交互首字退化、长任务饥饿、批任务积压不收敛 |
| 前缀与 KV | 分别改变前缀复用开关、KV 配额，记录命中、重算、驱逐 | 不同授权域共享敏感状态、显存超限或尾延迟恶化 |
| 量化 | 同一父权重与题单，独立登记每个精度制品 | 金额、引用和工具参数出现新增关键错误 |
| 推测解码 | 固定目标模型，更换草稿模型或提议长度，报告接受率和额外显存 | 有效吞吐无收益或输出质量退化 |
| Prefill / Decode 分离 | 总 GPU 数相同，对比共置和分池，测量 KV 传输与队列 | 拷贝开销抵消收益，跨域传输未批准 |
| 异构池与伸缩 | 按兼容模型、显存准入、预计等待选择池。固定负载比较静态副本和弹性 | 租户长期挤占、反复扩缩、冷启动超限或无计量 |

### 调度落点

保留 [批次项目轮转](../../gateway/scheduler.go#L148) 与 [网关压力反馈](../../gateway/pressure.go#L36)。在线流式、长上下文和后台任务各自有上限及保底。先按授权和部署过滤，再按输入、输出预留及预测 KV 占用做容量准入。池内按项目累计可用 Token 额度，轮转时增加权重份额，先扣估算再按实际修正。大请求允许积累额度并随等待提级，仍受硬限制。跨节点总额由权威预留控制，不能每副本各发满额。已发流固定原实例。

控制器先只报期望副本数。以近窗待处理 Token、已验每副本有效速率和排空目标估算需求，取最小/最大副本约束。建议连续 3 窗超目标增 1，连续 10 窗低于下限且无待处理才减 1，冷却至少覆盖启动 P95。冻结窗口时长与缩容下限，采集缺失禁止缩容。应用前核对资源修订，扩容要等就绪与同制品验证，缩容先停止新入、排空和查单。过载拒绝不转移到未经许可的云端。

<a id="a19"></a>
## 5. A19 蒸馏、微调与模型登记

**进入条件。** 先找高频且输入输出边界明确的分类或抽取任务。若主要失败来自权限、缺知识、时效或错误工具，先回 A03/A04。模型负责人逐项确认训练、衍生、教师输出使用、存储位置和可分发范围。任一来源缺证明不进入训练。盲测、线上原始对话、凭据和受限个人资料默认排除。

1. 模型侧建立 `dataset_revision(id,purpose,source_manifest,rights_ref,redaction_ref,family_split_digest,expires_at)` 和 `training_run(id,dataset_id,base_digest,teacher_digest?,method,seed,config_digest,resource_cap,checkpoint_ref?,eval_ref?,state)`。制品保留父模型、分词器、模板、精度、训练代码和运行参数。权重存现有受控制品库，控制面只登记版本与摘要。
2. A 现有最佳 Prompt 加检索，B 同一小模型未训练基线，C 已审核教师输出蒸馏，D 人工金标监督微调。C 先过滤无引用、冲突和教师错误，D 先做小规模适配器试验。两者按题族和时间隔离，固定同一验证预算，对照通用能力与专业能力。不可用教师时只做 B、D，不私自换教师。
3. `DRAFT → RIGHTS_CHECKED → PREPARED → TRAINING → EVALUATING → CANDIDATE / REJECTED`。超时、超预算、出现不允许样本或校验失败即停，恢复只能从同数据、同配置的已核检查点。微调平台首版只收受限作业状态和实验摘要，`GET /training-runs/{id}` 比较每类质量、遗忘、延迟和费用，无任意代码执行入口。
4. 估计回收任务量 = 新增训练与验证总成本 / 单任务净节省，分母非正或回收期超过可用期则不晋级。用 A02 比较关键错误、通用任务退化和实际解决费用。胜者仅作为候选登记，按原版本与灰度流程发布。若训练许可失效，先禁用相关制品，追溯所有派生版本并按来源约束处理删除或重训，不能只清样本表。

<a id="a20"></a>
## 6. A20 多集群与异地恢复

基线协调器不扩权。首版只读收集独立实验站点的健康与能力，不向通用控制面上传集群凭据。业务受限项目先静态绑定单一故障域，未确认故障隔离时维持原路由或拒绝。多集群选择与数据库主写切换分开批准。

- `pool_snapshot(cluster_ref,pool_ref,epoch,artifact_digest,region,allowed_purpose,headroom,queue_age,sampled_at,expires_at)`，U(cluster_ref,pool_ref,epoch)。`placement_revision(app,revision,primary_ref,standby_ref,resource_policy,authority_epoch,approval_ref,state)`，U(app,revision)。`failover_run(id,placement_revision,fence_ref,checkpoint_ref,first_valid_at?,capacity_at?,state)` 保存对照与回退。`GET /placements/{app}/preview` 解释每个候选接受或拒绝的依据。
- 先检查数据驻留、目标版本、权限与删除水位、预算权威可达、健康有效期和剩余容量。只对尚未出站的新请求按静态优先级、预计排队和余量排序。旧会话或 KV 不跨域复制。若入口与模型之间状态未知，按原请求查单，不向第二站补发。
- 切换顺序 `OBSERVE → DRAIN → FENCED → RESTORED → VERIFIED → ACTIVE`。先停旧写、核对未决请求，由唯一权威记录推进写入代际并拒绝旧执行者。无法证明旧站隔离则保持 HOLD。按 [I11](../iteration-2026-12/DESIGN.md#i11) 从独立清单恢复，断源重建原有 13 类及新增任务、实验、记忆、删除水位。确认原站不可回源，先补撤权和墓碑，再校验跨租户拒绝、同号不重扣和首个正确响应。
- 连续记录 RTO、RPO、满容量恢复时刻与二次故障。按事前签认目标判定。获准后仅让新请求进入目标，旧任务按原操作查单。切回须反向同步、重新隔离旧写者和再次审批。关闭调度器只停止新计划，不撤回已生效的权威代际，不自动恢复旧主写。
