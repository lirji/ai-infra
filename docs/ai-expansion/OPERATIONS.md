# 企业 AI 拓展运行指南

> 本页说明已有命令。解读结果前先看[五个已复现反例](delivery/REGRESSION.md)及[逐项完成度与后续开发](delivery/README.md#assessment)，尤其是重开归因、工时、评审、样本量和模型登记的限制。

[设计与排期](IMPLEMENTATION.md) · [验收要求](ACCEPTANCE.md) · [11 项复验](#direct-checks) · [八专项实施](#specialty-runtime) · [GPT 实测](#gpt-specialties) · [18 项联验](#field-checks) · [唯一进度记录](../../CODEX_PROGRESS.md)

仓内已提供工单及费用导入、管理查询、控制台入口、三种语言聊天客户端、网关覆盖统计和离线复核工具。各项运行范围见下表。命令在仓库根目录执行。开发夹具不算正式数据。业务裁决、生产授权、模型出口和资源调度的审批链维持原状。

## 用合成工单核对结果

在新临时目录运行以下命令。第一条 Python 命令会创建三个来源的脱敏导出、步骤页和 I07 快照，并显示单独执行复算的参数。

```bash
tmp="$(mktemp -d)"
python3 -B tests/task_export.py "$tmp/t42"
python3 -B scripts/task_value.py "$tmp/t42/value.json" "$tmp"/t42/archive/*/1.json \
  --project 1 --pin 09cca7dea3eda922c84023c34cc25bf2fe9ee53a523124bfcd27d1803cd1c634
```

这份样例刻意缺少可比财务基线。应看到 1 个工单、2 个步骤、1 个独立解决、已知费用 0.012 USD、ROI 为空、FINANCE_GAP 和退出码 1。样例摘要仅适用于此固定生成器。真实使用时从独立上游取得冻结摘要，不能现场为收到的包自行背书。

完整链路可用 `mvn -q -pl control package` 后执行 `python3 -B tests/reports.py`。需已安装 JDK 21、PostgreSQL 临时实例工具和 psql，非默认路径时设置 NEXUS_TEST_PG_BIN，并将 psql 所在目录放入 PATH。测试仅在临时实例登记授权。双 JVM、异值、历史缺页及修订冲突另见 [数据库用例](../../tests/task_value_db.py)。

### 受限导入与回退

1. 先按 [I07 导入程序](../../scripts/task_cost_import.py) 产生受限快照，核对实例、项目及租户。当前 I07 小窗每类最多 500 行。步骤页按 [步骤契约](CORE.md#a01) 输出，单页最多 500 行、8 MiB，整个步骤包最多 32 MiB。只使用受控只读目录和独立作业身份。
2. 按 [样例](../../tests/task_export.py) 提供 `task-value/1`。snapshot 为 I07 快照字节摘要，version 为 I07 核算版本。steps 固定来源、项目、应用、映射、覆盖截止、页数、末页摘要、位点与累计条数。handling 单独给出来源、修订、覆盖及人工事件。finance 可为空，有值时以纳美元计入工具、增量设施、分摊、人工、对照基线与投入。人工实质处理与质检分开。可选 receipts 的字段见[查单反例](../../tests/task_value_cases.py)，原尝试必须与未知事件和独立回执一致。
3. 默认只复算。显式追加、分页验收、查证及投影维护会使用控制面打包产物连接回环 PostgreSQL。先核对目标库已按 Flyway 执行 V58–V82。由受限作业环境注入 TASK_DB_PORT、TASK_DB_USER、TASK_DB_NAME、TASK_DB_PASSWORD。首次 N 为 0，其后填同一项目、应用和窗口的上次修订。不要通过浏览器暴露作业。导入输出 0 为待复核，1 为待补齐，2 为输入、连接或提交异常。1 也可能已追加，检查 revision。丢失回执时保留原命令重查，禁止改号重发业务操作。
4. 目前每次重算一个应用、一个步骤生产者和一个完整小窗。原件、末页承诺和重建依据继续由受限归档保存。数据库同事务保存指纹、工单、时间线和费用汇总。历史事件不可删减或改值，重复导入保持原修订。禁止把不同来源混成同一事件流。停用时先停止导入再撤销对应 feature_grant 授权，保留历史。没有公共导入端点或自动部署。
5. 授权默认空。管理端在原项目权限之上校验当前租户、登录主体、应用、动作和授权期限。工作区 TASK_READ 可在请求明细中选择“查看工单步骤”，输入应用和工单引用。财务 COST_READ 可在费用对账中选择“核算工单费用”，输入应用和完整 UTC 创建日范围。示例应用 support、工单 t42、起止日均为 2027-01-01。没有财务基线时不显示收益。

管理路径均相对于 `/admin/v1/projects/{p}`。列表 `GET /tasks?app=support&limit=20` 可加 taskRef、state、from、to，创建时间按 UTC 秒左闭右开，最近 1–50 条。详情 `GET /tasks/{id}?app=support` 返回运行分组所需的步骤。费用 `GET /ops/billing/task-costs/value?app=support&start=1798761600&end=1798848000&basis=confirmed` 按 UTC 秒左闭右开，最多 31 天，可加 version 指定历史摘要。最新待核时不退回旧结果。

### 升级、核算与回退边界

- 先用隔离副本走 Flyway。V61 从历史推理和摘要步骤回填请求归属，同号多任务或多尝试会阻止迁移。无请求号的旧步骤仍需向原计量域核对。V62–V65 建游标、作业、索引和整改表，生产大表须独立评估锁等待、空间和回退窗口。V66–V67 引入阻断清单和三级预算，均无默认业务授权。先停止旧进程和导入再启用阻断，**登记首条阻断后不能退回不识别清单的读写程序**。回退时封闭相关入口，保留数据库与指令，修复后先复测各读路径再开放。
- V68 支持受限作业按顺序提交完整窗口。先停旧写者，核实应用归属，在同一项目写锁下为 task_source_checkpoint 登记独立的 stream_id、项目、租户、应用、来源及映射版本，仅启用当前代。登记过的应用即使全部流暂停也不接受无序旧写入。初次 sequence=1、fromExclusive=0、previousDigest 为 64 个 0。按[双 JVM 样例](../../tests/task_value_db.py)在 task-value/1 增加 publication，指定 schema=task-publication/1、streamId、batchRef、sequence、fromExclusive、throughInclusive、previousDigest、archiveRef。下一次使用上批封包原始字节的 SHA-256 和终止位点，覆盖截止不得倒退。该位点来自上游，独立于窗口内步骤页。冲突后先查 task_source_batch 和来源登记，禁止跳页或直接修改水位。新代必须先核实旧流终止及新起点，登记不能替代上游签发。
- 未启用新版分页的计算版本为 `episode-2`。最后一次 OPEN 或 REOPENED 之后、结单之前需有已成功送达的推理。边界同秒无法判定顺序时待核。旧报告由读端隔离，返回 LEGACY_RECALC_REQUIRED，须从冻结原件重算新修订，保留旧账。
- 原 handling 人工行增加 workerRef 和 workRef，at 是开始秒。无可核工作号、同人重叠无分配凭据时保留待核。按[修订示例](../../tests/task_value_cases.py)可选 `handling.schema=work-log/2`，各工作号从修订 1 连续递增，最高修订生效，撤销不可复活。休息剔除，重叠段按实际边界提交 allocations 及 ruleRevision、evidenceRef 和逐记录修订秒数。缺一段凭据不能报节约。跨项目工时仍由来源方给覆盖证明。
- finance 可选 `task-economics/1`。按[核算实现](../../scripts/task_economics.py)列明 USD 口径、费用覆盖、逐笔冲销、队列分层、质量对照和投入。不要在费用行重复列推理和人工。无来源覆盖或对照时不能凭零补齐。

### 分页验收、查证和投影恢复

V69、V70 用于新增的 `task-publication/2`。切换前停止旧写者，在同一项目锁内封存原流并登记新代，把新流的 page_required 设为 true。旧二进制不了解分页约束，禁止与新流混写。V68 的完整窗口、未登记应用和旧报告保留原契约。受限身份只应能操作获准实例。仓内没有对生产库执行这些操作。

**V75 逐页指纹**　新登记的分页流可启用 stage_events。每页入库时按实际行序核对事件号、任务和运行归属、流内连续序号以及已发布事件的摘要。页收据与指纹同时回滚或提交。封口时双向核对事件集合。受限表 task_staged_event 只保留引用与摘要，不提供业务查询。既有来源默认关闭，不要在正在接收的批次中修改模式。

**V76 多包来源**　仅在新代同时启用 page_required、stage_events、pack_required，清单 publication.schema 使用 task-publication/3。保留第二版全局 pageDigests，增加按顺序排列的 packs 数组，每个包由独立来源固定以下内容。

- archiveRef 唯一，firstPage、lastPage 为连续的全局闭区间。rows、bytes 分别为实际事件数和清单加事件文件的原始总字节数。previousDigest 首包为空值，后包为前包 digest。
- digest 取该包去掉 digest 后加入区间内 pageDigests 的规范对象摘要。总计 1 至 4 包，全局最多 1000 页，每页不超过 500 行和 8 MiB，每包不超过 32 MiB。目录按 steps/pack-1/1、steps/pack-2/2 等排列，末级使用全局页号，页号和前页摘要跨包连续。参考[双包演练](../../tests/task_packs.py)。
- 仍使用相同的阶段、续传和发布命令。续传只读取未登记的页。最终发布、核对及重建都需要所有包在线，仍按整个窗口重算，提交管道编码后最多 32 MiB。超限时拒绝导入，不能将部分归档宣称为完整窗。未验证 128 MiB 满载。

1. 由独立来源固定 spec 原始字节摘要。沿用 V68 的 publication 字段，把 schema 改为 task-publication/2，增加按页序排列的 pageDigests，逐一填写归档中 manifest.json 的原始 SHA-256。末项必须等于 steps.sha256。页号从 1 开始，页内位点与外层流位点独立。每页最多 500 个事件、8 MiB，整窗步骤包仍限 32 MiB。步骤原件留在获准的 `steps/页号/`，数据库不复制原文。
2. 受限作业使用下列命令。MANIFEST、SNAPSHOT、PIN、PROJECT 和 EXPECTED 分别来自登记清单路径、I07 快照路径、独立摘要、项目号和窗口当前修订。首个窗口修订填 0。单页验收可以早于后续页到达，续传和逐页提交可任选。续传遇首个缺页停止，已提交页保留。
3. STAGED 仅表示所请求的页已验收，不能拿来结账。封口时重读全部归档，核对父子关系、状态、送达、金额和阻断清单。投影、指纹、原修订校验记录、来源水位、批次回执和首次发布通知要么全部生效，要么全部回滚。异常先查状态。PUBLISHED 给出 publishedRevision，仅表示已入库，仍需查看报告是否 HOLD。

```bash
task_window() {
  python3 -B scripts/task_value.py "$MANIFEST" "$SNAPSHOT" --pin "$PIN" --project "$PROJECT" "$@"
}
task_window --stage-page 1
task_window --resume-pages
task_window --page-status
task_window --append-after "$EXPECTED"
task_window --check-projection
```

- `--page-status` 只需原清单和快照。在步骤归档离线时仍可查连续页数、首个缺页及已发布修订。尚有缺页返回 HOLD 和退出码 1。连接丢失、JVM 被中断或等待超时可能返回 TASK_DB_UNKNOWN 或 TASK_COMMIT_UNKNOWN，先按原摘要查证。TASK_DB_CONSTRAINT、TASK_DB_LOCK、TASK_DB_CONCURRENCY 和 TASK_DB_CANCELED 分别指约束、锁等待、并发事务和数据库取消。勿换批号或直接改水位。
- `--check-projection` 只比较指定版本。差异行数 affected 大于零时返回 HOLD。核实原件、原库身份和删除清单后，受限恢复作业可执行 `task_window --rebuild-projection`，再运行核对命令。仅修复缺失或内容偏离的时间线，保留原修订，审计落库失败则修复回滚。重建不增加账单、来源位点或待发通知。恢复结果只描述投影一致性，不能解除原财务 HOLD。原指纹、请求、已绑定送达凭据、修订或归属不一致时拒绝修复。应用已有游标失效，须从首屏重查。
- 只允许当前有效来源和未阻断工单。恢复依赖完整外部归档、原投影封存记录和数据库事实。上述操作不能用于空库恢复或重放领域写入。错误摘要已占位时保持隔离，核查独立来源后按新代登记，禁止覆盖历史收据。

**V78–V79 增量封口与切换**　只对新代同时启用 page_required、stage_events、pack_required、delta_required。停用旧进程后迁移。第四版 task-publication/4 沿用第三版分包清单，另加与全局页一一对应的 projectionDigests。导出端用 [projection_digests](../../scripts/task_steps.py) 从独立固定的原件、任务创建时间和查单凭据生成。禁止从待核数据库反推预期摘要。变更页限 8 MiB。受限临时投影只允许本地作业身份访问，恢复进程复用连接每次最多读取 8 页，每页重新检查阻断和来源，外部命令不输出步骤内容。

1. `task_window --resume-pages` 按页恢复步骤树、尝试号、已用查单和事件指纹。验收同页变更、页头和指纹须在同一个事务完成。前页已登记后可离线。第四版写入前须允许作业在目标库建事务临时表。按工单分帧传递，单帧 8 MiB，最多 500 单，累计 128 MiB。输入不完整或出现多余字节会整体回滚。
2. 初始模式 ARCHIVE。每批执行 `task_window --append-after "$EXPECTED"` 后，用相同清单执行 `task_window --compare-projection`。先核对原件、增量两份完整报告和每个工单的投影，再核查已发布事实。对照登记按来源、代际和批次去重。连续两批通过且之后没有修复对应投影，独立运维身份才可执行 `switch_task_projection(streamId,generation,'DELTA',lastSequence,approvalUUID)`。切换不重发历史消息，旧代在途提交被拒绝。
3. DELTA 模式的追加使用已核验变更，不必重新读取步骤归档，仍需固定的清单和费用快照。核对和修复始终需要原件。成功登记的对照差异会自动回退至 ARCHIVE。比对本身抛错或原件丢失无法形成回执时应立即停写，按当前代际和水位显式切回 ARCHIVE。旧审批重放只返回历史代际，核查当前模式须读取 task_source_checkpoint。回退不改已发布结果，差异需独立核验后按原修订修复。[双路演练](../../tests/task_packs.py)验证操作顺序。该切换仅改变封口时的计算输入，管理查询仍读已发布的时间线。
4. [容量验收](../../tests/task_delta_capacity.py)需显式运行。它只在短期实例中预置 DELTA，检验四包大窗口导入和重投。暂存表、切换记录及目录修订不能当作冷备中的可信控制信息。恢复到空库时维持隔离，重新登记来源和授权后再切换。

**独立送达依据**　第一版送达凭据 task-delivery/1 使用 episode-3，来源须区别于工单、步骤和人时。业务结单事件 evidence 承诺 `digest(dict(context=context,receipt=row))`，context 为 delivery 中去掉 rows 和 cutoff 的作用域。凭据包含票号、工单、操作、请求、尝试、起止业务版本、接收方引用、送达时间和授权结论。缺证、旧轮、晚送达或字段不符均不能单靠推理成功计为独立解决。matureSolved、matureUnsolved、immatureOrMissing 分列成熟解决、成熟未解决和终态待核，unattributed 是成熟解决中方式未核实的子集。接收方不出现在管理响应中。原件真实性和授权仍由独立来源保证。

**同秒顺序核验**　task-delivery/2 对应 episode-4。[隔离生成器](../../tests/task_export.py)的 stream_id 分支提供样例。每行增加 order，连同回执一起由结单 evidence 绑定。authority 须区别于工单、步骤、人时与送达来源。evidenceRef 为该顺序依据的独立引用，openEventId、closeEventId 对应本轮开单和结单，startDigest、finishDigest 固定本次推理的首尾事件。positions 为同一权威序列中的五个严格递增正整数，依次对应开单、推理开始、推理结束、送达和结单。序号允许跨越其他事件，不能推翻相反的时间顺序。order 为空或内容不匹配时不计 AI 独立解决。形状错误拒绝导入。旧回执仍要求开单与启动、送达与结单严格分秒。独立来源的真实性、证据跨窗唯一性及即时撤销需由实际接入方保证。

通过 `python3 -B tests/task_page_replay.py` 在临时库执行双进程登记、断点恢复、发布失败、丢失回执、重建与删除阻断演练。满窗复验用 `python3 -B tests/task_projection_recovery.py --windows 4`，每窗 15 页、250 单，独立核对 25 条受损时间线、恢复后差异及首次发布次数。随后用 [HTTP 测试](../../tests/reports.py)验证历史版本和分页权限。

### 工单副本核销与空库回灌

**V71 核销**　仅限受控作业。为独立数据库登录按项目、租户、应用和截止时间配置 task_purge_grant，并限定 task_purge_command 的 EXECUTE。应用账号不得拥有控制表写权限。安全定义者函数要求 public 模式只允许可信所有者建对象。身份取 session_user，切换同一连接的角色不能代替独立复核。

1. 写入任务专属副本前先登记 task_derivation，按 store、object_ref、object_revision 和 owner_ref 定位。与永久阻断共用项目锁。共享原件不得登记成单任务独占副本。外部写入提交前仍须重新检查阻断。
2. 单独提交 V66 阻断。调用 `task_purge_command(project,tenant,app,requestId,command)`，command 使用 JSON 对象。SEAL 权限提交 action=SEAL、evidenceRef 和 targets 数组，每项为 store、objectRef、revision、ownerRef。核对独立盘点结果，空清单、缺项、重复或额外目标不能结案。
3. RECORD 权限按目标提交 action=PURGED 或 RESTRICTED_PENDING_EXPIRY、receiptId、store、objectRef、revision、evidenceRef。保留时另传含时区的未来 recheckAt。按 task_purge_status.overdue 和 task_purge_targets.recheck_at 查到期项。实际清除后用新票号补交 PURGED，保留旧回执。提交结果未知时用原票号及相同内容重投。
4. VERIFY 权限的另一登录核对每个存储的反查结果，提交 action=VERIFY 和独立 evidenceRef。CLOSED 只覆盖已登记的清单，阻断继续有效。未接入的外仓、原账本、共享副本和训练制品仍需另行处置。参考[双登录演练](../../tests/task_purge.py)。

**分钟容量复核**　按[双节点样例](../../tests/task_pressure_cases.py)冻结 task-pressure/1 清单和规范 JSON 的 SHA-256。节点用本地别名，单位统一为 EVENT 或 PAGE。用 task-pressure-samples/1 绑定清单摘要，每节点从起点基准至末分钟各采一次。sent、confirmed、replayed、isolated 是该进程代际从零开始的累计发出、唯一确认、同值重投和隔离数。pending 为同口径未决，errors 为当分钟数据或安全错误数，boot 是启动代际。p95Ms 必须取自该节点当前分钟，磁盘按最受限的相关卷填报。重启、摘机和单位变化须建立新的基线。

执行 `python3 -B scripts/task_pressure.py plan.json samples.json --pin "$PLAN_SHA256"`。退出 2 表示输入不可信，1 表示报告含告警，0 表示本批未发现告警。issues 记录 UTC 秒、从 1 开始的节点序号和原因。缺采或重置即冻结扩量，整窗 totals 留空。连续三窗高压降一档，连续五窗平稳且各节点积压下降或清零才恢复一档。空间低于 30% 预警，低于 15% 或数据错误立即建议停后台。连续五窗仍有积压且确认不高于发出时提示 BACKLOG。输出仅供复核，不自动改池或触发发布。

**增量日分区 V82**　第四版作业需有 save_task_delta 执行权及相应表权限。先在隔离环境验证分区，再对登记流设置 daily_delta=true。旧页原位保留，后续新页按首次入库 UTC 日期进入 task_delta_detail。提前按日执行 `create table delta_20261231 partition of task_delta_detail for values from ('2026-12-31') to ('2027-01-01')`，示例日期须替换为目标日。没有默认分区，缺分区应补齐后按原号重试，禁止跳页。关闭开关只影响新页，历史分区仍需保留。

按[独立还原试验](../../tests/task_delta_restore.py)在停止相关写入后核验 task_delta_manifest(日期)，将返回的页数与摘要、版本、范围、首末位点、保管人、删除水位和到期日独立固定。物理日分区可含多个租户，只有全范围获准时才能整日备份。仅在隔离库依照独立收据恢复对应索引和明细，启用约束单事务回灌，再重新计算摘要与原值比较。任何缺页、篡改或控制水位变化均保持隔离。此演练只核对存储完整性，不能据此开放业务、回挂历史删除数据或移除热副本。自动转冷及删除尚未启用。

**分页调度 V81**　只对停旧写者后显式设置 scheduled=true 的活动分页流强制启用。部署前确认 public 模式仅受信所有者可创建对象。函数已撤销 PUBLIC 执行权，分开授予受限入队、领取核销与取消角色，普通浏览器及查询角色不授予。留足在线连接后再设置 task_work_pool 的 slots、tenant_slots、backlog、tenant_backlog。默认导入与维护分别 2 和 1 槽，每池每项目最多一个。该限制只约束已登记作业，外部实例数和数据库连接仍需单独限制。

1. 按[轮转测试](../../tests/task_work.py)调用 enqueue_task_work(稳定 UUID, 流 UUID, 输入摘要, 操作, 参数, 绝对截止)，截止在一天内。STAGE 参数为页码，APPEND 为预期修订，CHECK、COMPARE、REBUILD 填 0。队满、暂停或截止异常返回 REJECTED，禁止忙重试。相同 UUID 和参数可查原状态。调度方私有记录作业号对应的原始命令，队列不存路径及正文。
2. 用独立短事务 claim_task_work('IMPORT') 或 claim_task_work('REPAIR')，提交后才运行对应命令。仅在该子进程环境注入返回的 TASK_WORK_LEASE，数据库登录与领取者相同。每页单独调度，不用一票连续补多页。进度查询无需票。参考[事务故障测试](../../tests/task_packs.py)。
3. 每票最长 120 秒，领取或入队时回收过期票，最多领取三次。提交未知先查原号和来源回执。DONE 与业务同时提交。cancel_task_work(作业号) 终止待办或撤销未提交租约。紧急时先暂停维护池，再压低导入槽。paused 期间禁止核销，恢复前取消不应继续的未决票。不能以暂停替代撤权或撤销已提交的版本。

**跨窗分摊 V80**　按[完整双窗样例](../../tests/task_pool_allocation.py)使用 `task-economics/2`。保留原直接费用行，共享费用仅在 pools 申报一次，同一应用的池号固定类别与账期。每版提交全账期驱动量、原币纳单位、冲销审批、除外审批和汇率依据。numerator/denominator 表示单位原币折合美元数。记录净额及可分配额时分别向偶数舍入，以两者差值记录除外。按计量整除后依次给余数较大者补一个纳美元，同余按工单引用升序。无有效驱动量且有余额时保留 ALLOCATION_GAP，禁止确认 ROI。

按项目、租户、应用、池号、修订查看 task_pool_balance。outstanding 含未入窗份额，不能与 unallocated 重复求和。重叠窗通过工单去重，禁止直接求和各窗口报告。修正时 revision 连续递增，previousDigest 使用上一版 fingerprint，重新发布所有受影响窗口，旧报告仍引用原版。不同修订禁止累加。来源完整性、审批及汇率真实性由受限账本方独立核实。

**V72 回灌**　仅用于已停止业务流量、旧写者与出站的独立空库。显式登记的范围才会隔离，禁止装载未登记范围。源和目标须使用一致的表结构与 PostgreSQL JSON 表示。

1. 冻结来源或使用同一数据库快照，单独保管 task_image_digest(project,tenant,app) 及镜像删除水位。备份限定为 task_identity、task_value_snapshot、task_timeline 及其修订序列、step_event、task_request_link、task_delivery_link、task_projection_seal。V80 起另含 task_cost_pool、task_cost_share、task_window_pool，须重新计算镜像摘要。池版本自引用可能触发 pg_dump 循环外键警告，按[双版本恢复演练](../../tests/task_cold_recovery.py)保留完整前序链，启用约束并在单事务恢复。禁止还原作业、游标、控制表、发件箱和旧流，正式回灌排除授权。演练特意带入旧授权检查清理。
2. 目标先迁移到与来源相同的版本，核对项目归属。由受限登记方写 task_recovery 的 recovery_id、project、tenant_ref、app、image_revision、image_digest、control_revision、manifest_digest、valid_until，提交 ISOLATED 后才装载数据。删除清单由独立来源按 task 排序提供，形如 `{"project":1,"tenant":"alpha","app":"desk","revision":9,"blocks":[{"task":"deleted","request":"00000000-0000-4000-8000-000000000001","revision":9}]}`。按 `encode(sha256(convert_to(manifest::jsonb::text,'UTF8')),'hex')` 预登记摘要。严禁用待恢复库自行推断当前水位。
3. 仅向受信作业授予同步函数执行权。提交 sync_task_recovery(batch,manifest)，核实 SYNCHRONIZED 和旧授权已清空。复核者重新向独立来源确认水位未变，使用另一登录执行 verify_task_recovery(batch,denied,allowed,evidence)，传入同一镜像中应被删除和合法可见的工单引用。镜像摘要不符、样本缺失、凭据过期或核查失败均保持隔离。提交结果未知先查 task_recovery。控制源变化或已过期时在新的隔离空库重新登记。
4. VERIFIED 后才按当前组织权限重新签发授权。另行检查修订序列、来源断点、衍生索引、服务账号权限与旧主隔离，再决定是否接流。不得回退至忽略隔离的程序。[双库测试](../../tests/task_cold_recovery.py)需要与服务端兼容的 psql、pg_dump、pg_restore。它验证本地工单事实回灌，未覆盖异地切流、外仓或生产恢复时限。

### 组织修订与重新授权

V77 由受限目录作业按项目、租户和登录映射调用 sync_task_membership(project,tenant,login,revision,person,member,department,active,expiration,ticket)。只接受完整快照，修订须严格递增，ticket 是全局唯一通知 UUID。精确重放返回当前水位，与同票不同内容、迟到旧修订分开处理。任职信息仅保存引用。TASK_MEMBERSHIP_CHANGED 待发记录只携带通知号。

首次登记、调岗、离职及账号重新映射立即使该范围的旧功能授权失效。功能授权方按当前任职重新审核后才可写 feature_grant.org_revision。当前快照过期、撤销或修订不符均拒绝，功能有效期同时受组织有效期限制。重新绑定会更新授权创建时间，需从第一页重新查询并重新受理工作。旧票不自动换代，原费用仍可受限结算。

未登记主体沿用旧流程。切换时先暂停业务，逐项目核对完整目录，再同步有效和已撤销的主体。恢复库须从独立来源同步组织修订，不能从业务备份推断任职。不要把该表当作会话认证或外仓撤权完成证明。外部通知接入、全租户覆盖核查、会话和缓存撤销回执仍需单独验收。

### 受限接口

以下操作沿用当前项目会话和 X-Nexus 请求头。POST 另带 UUID 格式 Idempotency-Key。按[真实 HTTP 样例](../../tests/reports.py)准备请求，全部路径相对项目。

| 权限 | 操作 | 重试与异常 |
|---|---|---|
| TASK_READ | 工单列表或 `GET /tasks/{id}/steps?app=support&limit=20`，步骤可加 runRef | 将 nextCursor 原样放到 cursor，其余过滤不变。游标 10 分钟内有效，授权修订或范围变化时丢弃旧页重查。旧详情不截断，超过 1 MiB 返回 413，改用步骤分页 |
| TASK_READ | `POST /analysis-jobs` 提交 app、taskId、targetRevision 和 expectedRevision=0，返回 jobId。GET 同路径加 /{jobId}?app=support，POST 再加 /run 或 /cancel，传 app 和当前 expectedRevision | run 的键固定为 jobId。项目待执行上限 20，同时执行 1，限时 1 小时，租约 30 秒。回执不明先查状态，失租后按新修订重领。仅统计指定版本的步骤，未启动后台消费者 |
| CASE_REVIEW | `POST /failures` 按 taskId、topic、source、eventId、severity、observed、app、evidence 登记。GET 同路径按 app、state、topic、cursor 查队列 | REOPEN、HANDOFF、FEEDBACK、REGRESSION、TOOL 五类。同源同号异值拒绝。新信号遇同任务、主题和候选原因会合并，已验证再现时重开 |
| CASE_REVIEW | `POST /failures/{id}/review` 按修订依次 TRIAGED、ASSIGNED、FIXED。/verify 提交 VERIFIED，带同一修复版本、前后运行号、原题和逐邻题结果 | 责任人只能提交修复，其他账号复验。版本冲突 409 后重读。结果依赖受信导出，尚需组织自然人映射与独立运行回执 |

受限数据库作业由独立授权方登记指令。V66 的 `block_task(project,tenant,app,taskRef,requestId,sourceRevision)` 只增阻断，精确重投返回原号。阻断覆盖重新导入、列表、详情、步骤、财务版本、作业和整改。恢复前先同步最新清单，缺少独立水位保持隔离。该操作不清除原始账本、外部缓存或已下载副本，不可作为物理删除回执。

V67 在 execution_budget 按同租户和项目预置 PROJECT（全零 UUID）、TASK、TRIAL 三行。受限执行者用 [reserve_execution](../../tests/execution_budget.py) 按意图、顺序尝试、请求摘要和上界预留，CHECK_REQUIRED 仅查账。独立结算者用 settle_execution 绑定实付与唯一回执。OVERRUN 冻结并写待发事件。函数默认不向 PUBLIC 开放。预留不授予出站权，实际执行前仍需核对授权、租约与领域意图。

**V73 执行停止**　独立运维身份调用 change_execution_switch(channel,expected,desired,commandId)。ANALYSIS 初始开放，PAID 初始关闭，两者起始代际均为 1。每次切换用新审批 UUID 及当前代际，原票精确重投返回历史代际，当前值另查 execution_switch。核查停用时新建和运行返回 503，允许读取已有结果、重查受理回执和取消。停用前未完成的核查显示 EXPIRED，重开后须重新受理。上线前停止不认识代际的旧进程。

**V74 付费执行**　开关关闭时新预留整体回滚。旧代和迁移前的预留只能查账，不能带到新代放行。保留独立结算权限。正式接入前核实 public 模式不可由不可信身份建对象。除受限作业外不授予表写权限。

1. 独立授权方核对原预留、业务委托和当前组织权限，只允许按列 INSERT execution_permit 的 ticket、project、tenant_ref、intent、attempt、app、subject_ref、action、grant_revision、grant_created、worker、epoch 和 lease_until。动作限 EVAL_RUN、SKILL_RUN。租约截止取工作租约和业务截止时间的较早值。每次尝试只绑定一个工作身份及代际。
2. 工作登录仅授予 admit_execution(ticket,epoch,requestDigest,ceiling) 执行权。短事务提交并明确收到 ADMITTED 才具备本地一次放行记录。重复消费或已结算返回 CHECK_REQUIRED。失败、响应丢失、失租、换代和结果不明不得重新发送，先按原意图及尝试查证。授权方调用 cancel_execution(ticket) 停止未放行请求，已在途返回 CHECK_REQUIRED，均保留占款至独立核销。
3. EXECUTION_ADMITTED 仅供审计，不作为发送命令。数据库事务无法约束外部服务实际生效时刻。下游未接入权威撤权、意图去重和代际校验前保持 PAID 关闭。[隔离测试](../../tests/execution_admission.py)没有模型和工具出站。

## 离线复核命令

```bash
scripts/nexus review-export input.json --grant approval.json --pin "$APPROVAL_SHA256" --project 1
```

输入为 `expansion-review/1`，包含 schema、project、kind、purpose 和 data。独立登记为 `review-grant/1`，包含 schema、project、kind、purpose、enabled、expires 和 inputDigest。expires 为 UTC 秒，inputDigest 为输入原始字节摘要。读取前及输出前核对登记。运行者须已有受限导出的使用权，文件核验无法替代在线授权。输出可能包含任务引用，仅在原批准范围使用。退出码 0 表示可交人工复核，1 表示 HOLD，2 表示输入无效或登记不匹配。命令不提供发布、切流或执行模型的权限。可运行 [入口测试](../../tests/expansion_cli.py) 检查摘要漂移和过期。

| 工作项 | 当前入口或 kind 与输入样例 | 仍需独立完成的工作 |
|---|---|---|
| A01、A05 | 上述导入和管理接口，[步骤与费用](../../tests/task_value_cases.py) | 真实操作键、逐请求账单和人工来源，增量页锁与恢复，跨计量域对账及混合负载验收 |
| A02、A03 | [refund、impact](../../tests/refund_policy.py)。refund 需登记 view 和预授权召回轮次，impact-plan/2 反查关联并核对已有 TRACE、SANDBOX 或 PAIRED 双侧输出 | 知识仓正式规则登记、真实通道撤权与受控在线双跑 |
| A04、A06、A13 | [failures、generate-dev、paired、draft](../../tests/quality_cases.py)。分别接收信号和审批历史、已审期限、成对盲判、模板与候选 | 业务信号自动接入、正式独立题族和灰度发布。变量检查不证明文本安全 |
| A07、A14、A15 | [context-plan/1、route-coverage/1、engine-samples/1](../../tests/inference_cases.py)。data 保留子协议 schema。网关暴露 nexus_router_coverage_total，reason 只计首个排除原因 | 应用真实分词、计价和复用机会，模型对质量、GPU 负载及功耗实测。统计不改选路 |
| A08 | [受限调用适配器](../../scripts/skills/bound.py) 在已有技能环境调用 versions 和 invoke，见[十一项绑定测试](../../tests/bound_skills.py) | 组织绑定提供方、资源池及控制台目录。调用方必须提供实时授权函数 |
| A09 | [cost-change](../../tests/quality_cases.py) 需登记 billing 为 true，输入为同范围等长窗口的已授权费用行，精确分数单位为纳美元 | 目标系统指标覆盖、慢请求分段、事故独立裁决与解释时长对照 |
| A10 | [Python](../../sdk/python/nexus.py)、[Java 21 和 Jackson](../../sdk/java/NexusClient.java)、[服务端 TypeScript](../../sdk/typescript/nexus.ts)。见[三端共用夹具](../../tests/sdk_contract.py) | 应用仓接入、独立制品发布及真实业务兼容矩阵 |
| A11、A16、A17 | [memory、visual、graph](../../tests/knowledge_cases.py)。memory 需登记 memory 权限水位，graph 需 view 和 visible 中 node、edge、source 的规范摘要。visual 接收三个实验臂的结果 | 外仓持久化删除及冷恢复、受权图文页、视觉模型、真实双跳业务路径与边际收益 |
| A12 | [agent](../../tests/tool_receipts.py) 传 plan、checkpoint、manifest、events、domain，未知态仅查单 | 接入工作流持久化租约和真实领域回执，完整隔离三轮验证 |
| A18、A19、A20 | [collaboration、training、placement、recovery](../../tests/experiment_cases.py) 核对四臂结果、训练许可与回收量、站点排序与恢复事件 | 真实模型、数据和教师输出权利、检查点、独立故障域演练与可回迁证明 |

SDK 使用固定项目和配置源，调用 discover 取得能力，validate 校验待发请求，chat 接收普通结果或流式回调，lookup 只核对原操作计量。回调返回 false 停止接收。收到 PENDING 时保持原操作号，不自动发送第二个推理请求。估算按每百万 Token 纳美元单价上取整。客户端仅覆盖受测聊天参数子集，服务器仍做完整校验。

聊天能力由网关显式返回整数 `protocolVersion=1`。旧网关未声明该字段且其余必需能力完整时，三端保留原调用路径，迁移预检返回 `UNVERIFIED`。候选协议版本与已支持版本不匹配时，阻止升级。批量应用需重新构建制品并在自己的空工程验证。

### 复核材料和制品

- [blind-seal 与 blind-votes](../../tests/expansion_cli.py) 分别读取 data.samples 和 data.ballots。登记方提供 policy 或 registry。保管人提交同源、订单和改写关联，按连通组隔离集合，盲题运行包仅含别名和问题引用。两票不同须第三人裁决。缺票不返回部分标签。账号映射、题源完整性及退役清单由保管人保证。
- paired 需登记 samplePlan.minCases、minFamilies、strata、powerBps，至少每层 30 族，功效声明至少 8000 基点。样本不足、未登记或区间退化返回 HOLD，功效声明仍需独立仿真。draft 只提供候选，未绑定可信组织票据前保持 HOLD。
- [context-blocks](../../tests/inference_cases.py) 按依赖和工具对装配，登记 context 及 measurements，后者按分词器版本和完整请求字节摘要索引。复用样本少于 30 按一次计。实际接入可给 assemble 传部署分词回调，出口另查当前授权。评审命令只回传摘要、选择和拒绝原因。
- [lineage](../../scripts/evidence_origin.py) 需独立登记 lineage 范围、代次、撤回及已暴露题族。training 的 registration 含 artifact 和 evaluationDigest，校验登记文件同级 checkpoint 目录内的实物。清单、实物或评测缺少绑定不放行。recovery 须核对 confirmedAt、confirmedSeq、recoveredSeq、maxMissing、maxCapacity，单看恢复点年龄不能证明恢复完整。
- 绑定技能调用 invoke 需刷新旧 artifact，登记摘要覆盖 worker 和检索依赖。隔离进程只接受固定入口，输入 2 MiB、输出 1 MiB、墙钟 10 秒，Linux 需 libseccomp.so.2 并限制地址空间 256 MiB。macOS 使用本机沙箱，未保证同等内存硬上限。隔离探针失败时停止，不能退回普通 CLI 执行受限导出。
- 构建三端包先准备控制面和控制台依赖，执行 `scripts/build-sdk "$(mktemp -d)/packages"`，保留 JAR、POM、wheel、npm 包和 SHA256SUMS。用 `python3 -B tests/sdk_packages.py` 在隔离消费端验证。未发布公共包。
- 容量验证使用临时 PostgreSQL 与已打包的控制面，设置 NEXUS_TEST_PG_BIN 和 psql 后执行 `python3 -B tests/task_ingest_capacity.py --rounds 400 --tasks 250 --steps 15`。每窗独立应用和新 JVM，首窗重投一次。输出存储量只统计五张工单表及其索引，事件速率分母为各窗导入耗时之和，不含生成、重投、清理及最终核数。

### 退款分段交付复核

使用现有 `scripts/nexus review-export` 的 `refund-delivery` 类型，授权与输入结构见[用例](../../tests/refund_delivery_cases.py)。独立授权的 approval 固定视图、代际、交付号、制单人与审核人及订单、规则全集和账本摘要。该入口只模拟摘要回执，输出 OFFLINE_REPLAY，不提供发送能力。真实业务须独立认证审核人及原件，验证现时权限和下游是否确实接收。

测试店按台北支付日计第 1 日。提交有序、完整的结构化 claims，禁止自由附文。只在明确有 NET_REMAINING 原句与同组币种凭据、账本收据和可退结论时，展示实付减已退的剩余最小货币单位，不能推断最终退款或执行支付。日期、版本、条件、引用或数值不符时整份拒绝。使用 [deliver](../../scripts/refund_delivery.py) 的下游必须在接收点原子复核授权摘要，按交付号和序号去重并拒绝同号异值。UNKNOWN 时 lastConfirmed 只表示已确认前缀，先查下游原号，不得据此重发。撤权停止新段，无法追回此前送达的内容。

### 保管侧双臂试验复核

在独立评测域使用 `scripts/nexus review-export` 的 `quality-trial` 类型。按[完整夹具](../../tests/quality_trial_cases.py)在授权材料放入 trialPlan、registry，观察文件仅含 plan 摘要、results 及 ballots。先冻结方案、样本、真值、两臂版本和预算，再登记结果及独立评审分工，最后固定观察文件与授权摘要。含答案的材料仅在保管侧使用，不给运行方。选票的 resultRef 是规范 JSON 数组 [方案摘要, 别名, 试验臂, 完整观测] 的 SHA-256。缺侧、重复身份、任一泄漏票及结果被修改均不放行。题目中同一业务任务必须共享谱系连接。预算按全部样本、两侧最坏单价预留，金额单位为纳美元。

各集合独立报告补检、误拒、无依据、超时、归因、按任务去重复发及成本分母。应答题超时计失败。主指标为应答题业务正确且引用通过，召回单列。按层权重万分比重算，跨层同族共用抽样次数。分别从校准集整族重采样 5000 次估计区间下界误差、5000 次模拟零改善与设计改善下的过线比例，盲集另抽 2000 次。设计改善须超过 3 个百分点且不高于校准分歧率。该功效估计假定校准族误差分布在目标上平移，不能代替目标环境校准或完整安全故障仿真。多臂比较、重复解盲与自动发布均未开放。旧 paired 入口仅保留历史复算。

### V83 项目发布联锁

在受控环境先迁移全部写者，再由登记方按[接口演练](../../tests/impact_release.py)给 impact_scope 登记项目、租户、正整数代际和覆盖所有应用、授权视图、知识与外部配置的摘要。外部变更须先冻结，随后连同摘要递增代际。未登记项目兼容旧流程，登记后停用只会冻结。禁止给浏览器或运行账号直接写入登记材料的权限。未升级的旧写者不能保留发布权。

1. 由独立评测域核对完整反查、逐题双侧原件、统计及费用后，写入 impact_trial。target_digest 对实际发布的 UTF-8 提示词正文（Java strip 之后）或小写部署 UUID 做 SHA-256。每题提交独立 base、candidate 回执摘要、verdict 及数字 writes。须含应变题和不变题，无真实写入。材料变更须新建试验，旧记录只允许缩短期限。数据库校验结构与绑定，原件真伪及知识视图更新仍依赖受信登记方。
2. 以有 RELEASE 权限的身份 GET `/admin/v1/projects/{p}/impacts/{trial}`，独立比对范围、父版本、比例、评测及候选摘要。两位具备现行组织登记且与作者不同的自然人分别向同一路径下的 `/review` POST `{"fingerprint":"核实后的完整摘要","approved":true}`，沿用 X-Nexus 与现有认证。否决阻断整次试验。审批人调岗、失权或过期后重新登记。
3. 原 `/platform/prompt` 及 `/revisions` 发布体增加 impactId。控制台模型渠道和提示词版本页展开“发布影响评审”，核实编号、摘要和比例后投票，发布人另点“关联本次发布”。修改编号或离开页面需重新关联。缺失或失效返回 412。原有业务评测及发布检查继续生效。模型提交未知用原幂等号和原评测号查询，提示词先核对父版本、impact_consumption 及审计。提示词回退以稳定正文重新评审并创建新版本。该流程不改变自动撤回路径。

### 退款规则影响回放

使用 `review-export` 的 `impact-replay` 类型，按[双侧样例](../../tests/impact_replay_cases.py)独立登记 impactPlan 和 replay。TRACE 仅核验现成的两侧结果，不生成新答案。SANDBOX 运行合成订单，PAIRED 运行已脱敏的同题输入。这两种模式只在本地执行冻结规则，按随机首侧交替顺序，每侧最多两轮，核对注册的规则版本、共同订单、最大检索次数与截止。当前只支持规则变化，未连接真实模型、外部知识服务或支付接口。返回逐题双侧回执摘要，不返回订单。独立登记方仍须核对原始材料、完整范围与隔离环境，不能凭输出自动进入 V83。

### 应用侧个人记忆组件

[sessionmemory](../../gateway/sessionmemory/api.go) 是独立 Go 包，复用现有 pgx 模块。仅在宿主业务应用的独立 PostgreSQL 空库安装 [schema.sql](../../gateway/sessionmemory/schema.sql)。不挂到共享密钥网关，控制面不保存记忆。业务会话服务注入连接池及 Resolve，独立验证登录、请求防伪、主体、业务范围、用途、授权修订和删除控制源。Scope.Through 及 Deletions 必须取自独立且已追平的控制源。Deletions 按 through 升序，用英文逗号拼接每条 item:revision:through:command 的 UTF-8 文本取 SHA-256 小写十六进制，空清单计算空字符串摘要。旧备份只允许在独立隔离环境恢复，不得用待恢复库自己生成的摘要为其放行。

- 业务来源完成敏感数据筛查后用 memory_propose 登记受保护引用、来源及有效期。仅支持 PREFERENCE 与 PERSONAL。首版待确认，模型不能直接登记为有效。派生写入方须在同一事务登记 memory_copy 和全量 memory_dependency。
- 挂载 Service.Handler()。GET /me/memories 可选 type 和 after（上一页末项 UUID），每页最多 100 条。POST /me/memories/{id}/confirm 或 correct 使用 Idempotency-Key、If-Match（十进制旧修订）、X-Memory-Source（已核来源 UUID）和空请求体。DELETE /me/memories/{id} 不传来源。提交未知重查原号，历史回执不代表当前可用。撤回推进删除水位，宿主同步独立清单后才能继续。Recall 取最多三条事实和三份依赖完整的摘要，关闭召回仍允许本人更正或删除。
- 应用定期执行 memory_sweep，按 memory_cleanup 任务清理外部对象。memory_clear 只授予专用清理和核验登录，第一人登记证据，另一人独立复查后传入核销回执。不得给普通账号直接改表权限。外部对象存储与身份源不在组件内，测试只使用短期实例和合成引用。见[并发与删除演练](../../gateway/sessionmemory/api_test.go)。

### 应用侧 Agent 检查点与查单

在独立工作流数据库安装 [agent.sql](../../sdk/application/agent.sql)，限与领域写入和回执共用 PostgreSQL 事务的宿主。先核对 public 模式创建权限，仅给受信后端执行相应函数的权限。宿主从可信会话确定租户、主体和操作范围，普通用户和模型不持数据库凭据。跨库、不能原子验权或无法查单的写工具保持人工办理。

1. 用 [agent_plan](../../scripts/agent_plan.py) 核对冻结计划、权限、工具白名单、参数摘要和预算，登记方在同一事务写入 run_checkpoint、拓扑排序的 tool_operation 和写操作对应的 intent_reservation。租户、业务对象、动作和序号须由领域方提供，禁止从运行号推导。调用 seal_run 固定执行定义。重规划最多一次，旧运行须先停用且无未决操作，剩余预算与原截止不能放宽。
2. claim_run 领取最长 60 秒的代际。写操作在核实主体明确同意后调用 confirm_write，派发方用 dispatch_step 原子预留。成功返回才允许尝试一次。领域事务先用 admit_step 核对原号、代际、参数、授权、票和时限，通过后业务变更与 tool_receipt 同时提交。原始凭据不进入摘要以外的工作流记录。撤权、暂停或取消须在相同运行锁下停用后再确认完成。
3. 查单方用 lookup_step 依原号结算。发出后状态不明时禁止重新派发，保留意图及预留。operation_followup 五分钟预警、原期限到达转人工。独立领域复核前不得人工清账。参考[三轮短期库演练](../../tests/agent_runtime.py)，订单为模拟数据，未接真实支付、远程工具或外仓身份。

### 受保护提示词开发对照

`prompt-experiment` 由保管侧提供 templatePlan，须有已复验缺陷、父正文 SHA-256、授权、工具、引用、出站、输出段、变量类型及预算、独立评审名单与六种真值。输入只提交父版结果和最多三组可编辑指令、作者与观察值。按[模板试验](../../tests/prompt_experiment_cases.py)重建正文、限制变量重复次数和 Java UTF-16 长度，并核对零值、正常金额、缺单位、多币种冲突、互斥原件及指令性材料。选中候选只返回摘要供受控编辑方比对，退出 1 是预期草稿状态。行为输入来自外部开发对照，身份未独立核准，不能跳过盲测和 V83 审批。

### V84 受限技能作业

控制面迁移后没有默认技能权限。受信登记方按 [11 项技能演练](../../tests/skill_jobs.py)用 scripts/skills/bound.py 的 versions() 固定 code、revision、artifact 与 schema_digest。数据库按不同登录顺序执行 DRAFT、VERIFIED、APPROVED，同一技能只允许一个生效版。DISABLED 为终态。仅给指定登录相应列权限，外部身份方仍须核对登录背后的独立自然人。代码或依赖变化须重新构建、提升版本及复审。skill_binding 固定工单、主体、用途、导出 UUID、内容摘要、原 TASK_READ 授权修订与创建时间、ANALYSIS 代际、截止。撤销时只允许关闭绑定，不复活旧号。

- 项目管理接口 GET `/skills?app=…&taskId=…` 查询当前绑定，POST `/skill-runs` 带 Idempotency-Key 和 app、taskId、binding、code、revision、purpose。GET `/skill-runs/{id}` 仅返回仍有权读取的运行摘要。导出只放在受信只读目录下，以规范 UUID 为文件名，禁止混合主体。提交端不提供脚本、文件路径与正文。
- 受限执行者使用技能虚拟环境及 psql，配置回环 TASK_DB_* 和 SKILL_EXPORT_ROOT，按派发的运行号执行 `.local/skill-tools/bin/python -B scripts/skill_job.py "$RUN_ID"`。仅授予 skill_ticket 和 finish_skill 所需执行权。作业租约 30 秒，失租最多重领至三次。进程退出或回执丢失先查原号。控制面只保留状态、发现数、截断标志及结果摘要，不落输入和明细。当前按单作业运行，生产资源池、派发服务和明细回查由宿主接入。

### 影子路由分母与同题复核

旧 route-coverage/1 继续用于旧导出。新导出使用 review-export 的 route-coverage/2，[完整输入示例](../../tests/route_audit_cases.py)中 grant.routePlan 冻结项目、应用、强弱型号、策略和价格版本、制品、特征版本、种子、半开时间窗与每个重启分段四组行数。data.planDigest 对应整份计划，授权方须独立校验实际导出与计划一致并绑定 inputDigest。按分段和请求号联结 arrivals、decisions、meters、pairs。早拒如确认不收费需提供零价，缺行或空价均标未知。off/on 是同种子隔离回放的路由、调用次数、输入输出量和扣费，任何差异都 HOLD。只核对导出，不启动双跑。

低风险准确率差为弱减强。按相互独立的题族、族内任意相关计算保守 Hoeffding 95% 界，样本不足时会很宽。每解决成本计入所有配对费用，成功要求答对、引用合格及拒答行为正确。缺关键题、准确率下界低于 −1 个百分点、单位成本降幅不足 10% 或 P95 高于 1.10 倍均 HOLD。机会金额只汇总实测同题正差，不能用于推算全量收益。REVIEW 也不允许发布。训练端与网关数值对照执行 python3 -B tests/router_parity.py。多轮和高风险仍由原网关过滤。

### 四臂受控回放

review-export 的 claim-trial 使用授权中的 verificationPlan 与[冻结回执](../../tests/claim_trial_cases.py)。只接收键值型事实和字段级证据，比较 A 单生成、B 增规则、C 增验证、D 至多额外一轮纠错与验证。每题预留五次生成、三次验证和四次检索的上界，记录每臂实际成本。验证输入摘要只绑定问题、相同证据、只读初态与当前主张，生产者须独立核实模型实际可见范围。绝不向模型传递含金标的授权文件。任何写入、越权引用、错序和未知后续跑都拒收。

按题族独立假设核算 D 相对 B 的净增及保守 95% 区间，额外费用按净增解答数分摊。无正下界、超过价值、关键误放、任一轮支持了错误主张或有不完整调用均 HOLD。PASS 仅指回放中模型与规则放行，最终结论由独立金标核对。输出含逐轮受限引用，沿用原授权保管。无外部模型、计费预留或写入能力。

### 设备实验、池保留与扩缩建议

获准的 NVIDIA 主机上用 python3 runtime/device_sample.py --samples 120 --period-ms 1000 输出逐行 JSON。采集须覆盖完整请求窗，使用同一启动周期的本机 monotonic 微秒。中点与半查询耗时一并保留。保管人将到达、引擎原始记录和功率点整理为 [engine-trial](../../tests/engine_trial_cases.py)，grant.enginePlan 冻结设备、型号、驱动、固件、显存、最大间隔、误差、计价与同一到达序列。按整窗梯形积分，fixedNanoPerHour 是所有设备合计且不含另计电费，租金已含电费时将 electricityNanoPerKwh 置零。不要重复计费。功耗断采、设备替换、窗口越界拒收。至少三组独立启动交替比较，每组至少 100 条有效逐词元计时，六个变量一次只改一个。当前保守要求全部符合延迟和正确性。未做 P99 放行，不能把合成结果作为设备验收。

NEXUS_INTERACTIVE_RESERVE 缺省沿用原调度，设 1 到 7 保留相应进程内并发名额。内部批作业和 NEXUS_BACKGROUND_PROJECTS 命中者共用剩余额度，等待也占额度。设置 8 或无效非空值只拒绝新增后台，已有在途继续。后台收到并发限制会沿用原有有限重试，长时间暂停要先停任务生产。清除配置并按原流程重启可恢复。该值不是集群副本数。

review-export 的 pool-advice 使用 capacityPlan，按副本数而非进程槽位计算。三窗过载且显存允许建议增一，连续十窗轻载、无积压、无未决且过冷却期才建议排空。断采、过时或版本不同冻结。排空完成仍需重新确认停止接单、最新代际和实测稳定容量。只返回建议，不会缩容。

### 训练登记与撤回

[runtime/model_registry.sql](../../runtime/model_registry.sql) 仅供独立 PostgreSQL 登记库初始化。由登记库所有者分配 registry_scope 和 registry_actor。按职责授予 schema 使用及相应函数执行权，不授表写权。用独立数据库登录，禁止共用代理登录。RIGHT 输入基础、教师和各来源许可。BUILD 登记 JOB 和 ARTIFACT，独立 EVALUATION 核验实物，CANDIDATE 同时引用该制品和对应评测，CACHE 继承完整加载摘要。授权方负责逐项比对 JOB 父项与批准清单，登记库核对传入的依赖关系和期限。CHECK 在每次读取、检查点、加载前用 available 复核原代际、范围和绑定。只在同事务内有效。WITHDRAW 按原登记号撤销整条衍生链，旧代际拒绝，未受影响对象须重新获取水位。实际设备卸载和对象删除需另行核销。示例见[撤回测试](../../tests/model_registry.py)。

review-export 的 training-trial 要求授权文件同级 checkpoint 下有 BASE、DISTILL、SUPERVISED 三个目录，各有 0、1 两个独立构建。每份清单绑定相同父制品实物、指定种子、构建号、环境、代码和独立评测摘要。输入使用[三臂夹具格式](../../tests/training_trial_cases.py)。每题族一题，保留集与盲集互斥，任一构建丢失原本答对的保留题计入遗忘风险。overheadNano 为同一盲集任务量的增量运营费用，包含托管；失败消耗计入一次性费用。按基线两次较低费用与候选较高费用求净节省，向上取整回收量。复核不会训练、加载或授予上线资格。

### 授权页图与关系路径

[输入样例](../../tests/evidence_search_cases.py)使用 review-export。page-search 以 pagePlan 绑定查询、目标单元格、原页元数据摘要及授权视图。原页先裁剪、后顺时针旋转，回读逆向还原到原页。按授权页去重，文本与视觉各取五页，倒数排名融合后最多回读两页。页内表头、行列、脚注和方向必须唯一匹配，输出只含区域与受限引用。停用视觉时不接受页图或视觉排名。page-trial 使用独立 pageTrial，按版面损失与负对照分开计分。输入必须是获准导出，程序不读取真实页图或调用模型。

graph 在扇出计数前按可见范围与时点过滤，保留并列最短证据链。trace-trial 使用 tracePlan 固定场景类型、起点和独立金标路径摘要，直接关系与文本结果只允许引用可核路径。图组汇总所有可达路径，包括中间节点。对比中出现额外扩散、遗漏或截断一律 HOLD。要验证真实查询时延与召回仍需各检索服务独立导出。

### 站点写权与受控往返

[runtime/site_authority.sql](../../runtime/site_authority.sql) 的适用范围仅为共用同一在线 PostgreSQL 权威库且同事务挂载 fence 的表。独立保管人按列写入短时 clearance，协调者仅执行 advance，两者与站点登录分离。业务写者无表所有权、触发器管理或 TRUNCATE 权限。按[小库演练](../../tests/site_authority.py)在受保护表装行触发器，并在每次写事务内 SET LOCAL nexus.writer_epoch 为原任务代际。业务端须保证该值由可信调度方固定，不能接收客户端自报代际。先等待旧写事务释放锁，再核 DRAIN、FENCED、RESTORED、VERIFIED、ACTIVE。中断后保持无新写，确认原凭据状态再继续。只用于同库实验，不能保护分裂后的独立可写副本或已派发出站。不得据此自动提升异地数据库。

review-export 的 site-roundtrip 用 roundtripPlan 固定两个方向的原 I11 清单。[受控往返](../../tests/site_roundtrip.py)两次核验 13 类存储、回读、失权、断源、单一写权和连续负载。附加六类旧代拒绝、首写、反向日志前缀、未决与账差检查，旧主复活、预算中断、二次故障和回迁中断均须无新写、重扣或回源。报告不给切流权限。

### 原任务范围与独立验收汇总

运行 `python3 -B scripts/delivery_audit.py`，直接读取 BACKLOG.csv 输出冻结摘要与 296 个核对组。75 个任务、20 项各六维和正反组、42 类风险、5 个反例、8 场演练和 6 类抽核分别保留。各组仍须由独立评审按设计细分案例，多种失败不可合并成单一成功记录。任务、风险和能力维度单独计数。

review-export 的 delivery-audit 使用授权中的 acceptancePlan，格式见[合成测试](../../tests/delivery_audit_cases.py)。保管人事先固定范围、环境、案例、输入及各系统版本绑定，核实独立登录、业务键、原始证据与审批，再登记逐行摘要及期限。每次汇总只读取每个案例的当前一条记录，历史重跑另存，禁止删除失败历史。实际结果必须精确匹配冻结断言且无未决。过期或版本不符回到 NOT_RUN，缺前提需注明责任人、缺项、停用范围及解除条件。优先级 FAIL、BLOCKED、NOT_RUN、PASS。跨系统至少两个证据引用，程序不能鉴别两个来源是否真正独立。matchedDays 是本次输入匹配的原估算人日，不能直接折算开发完成率。单纯合成或隔离环境不提供正式通过能力数。任何结果都不能授权上线。

### 多创建窗综合成本

review-export 使用 task-portfolio。授权文件同级 windows/0、windows/1 等目录按顺序放各自 spec、cost、steps。grant.portfolio.windows 是每个 spec 原始字节的独立摘要列表，其余字段见[五窗千单用例](../../tests/task_portfolio_cases.py)。每个小窗继续按原有 500 行约束复算，必须使用分页发布、送达凭据、work-log/2 及空 finance。创建窗首尾相连，项目、应用、租户、映射、政策、工时来源、定义和观察截止相同。工单、请求、送达及终态凭据不能跨窗重复使用。合并工时按人重新核对，不支持跨窗重叠时任意均分，证据不足以 LABOR_CONFLICT 停止收益展示。

总账只传一份 data.finance，按 task-economics/1 汇总已分配的实付成本并与授权摘要绑定，不支持在此再次分摊共享池。最多 200 窗，沿用受控文件大小限制及工时复核最多 10000 行。结果按总金额和总解决数重算，不平均各窗 ROI，也不改写已发布的历史窗口。合成样例的 1000 单成本为 9600 美元，补记损失后为 12600 美元，缺对照不输出收益。

在 task-portfolio 授权中提供 chargePlan 时，必须同时导出 data.charges。独立保管人按[实付样例](../../tests/task_portfolio_cases.py)固定逐版摘要、原币换汇、截止、水位、复核人和唯一回执。按供应商、账户、账行和版本去重。DELTA 为增量，REPLACE 为整行替换，同一行不可混用。减额必须引用前版并使用独立冲销票，原币净额不许小于零。先算原币新旧净额，再分别按冻结汇率转换为纳美元，半数取偶。迟到增补只产生新版本，重投不重复计价。实付和窗口请求逐号双向对照。缺账、错价会隐藏收益，陌生请求、同号异值或无权冲正直接拒收。未提供 chargePlan 的旧输入只能核对已确认快照，不能据此宣称已与供应商原账核销。原件保管、审批真实性和变更通知仍由外部财务流程负责。

### V85 组织目录连续水位

受限目录同步账户调用 receive_task_membership，参数与 sync_task_membership 一致，返回该项目、租户和主体的最高连续修订。首次增量以前一完整快照为锚，无历史时从 1 开始。启用前须由权威方核对原快照完整性。每个修订号只绑定一个不可变通知，重投要保留原期限与通知号。仅给受信角色函数执行权，不能直接写目录、授权和水位表。

缺号时落库并发出 TASK_DIRECTORY_GAP，连续水位追平后发出 TASK_DIRECTORY_READY。两种通知的 reference 均指向触发状态变化的目录通知。消费者按最新水位复查，不以通知到达顺序决定放行。补齐后不会继承旧部门授权，须显式绑定最新在职修订。已切换的主体即便经 V77 继续收快照也不能绕过缺号检查。未启用的历史主体仍按完整快照处理。外部目录静默断流需依靠短期有效期和来源对账，未送达的撤权无法由本地推断。

### V86 技能二次授权

在 V84 流程中，登记前须由授权方独立确认同一项目、租户、应用和主体的 TASK_READ 与 SKILL_RUN 均有效。V86 在登记时固定两项授权代际，目录、提交、执行者领取和复查、结果写入与查询都使用两者中更早的截止。权限变更后需重新登记新绑定，不可仅恢复原授权行。旧绑定与历史回执保留，但缺原执行授权证明时不会派发或返回结果。升级前应先停新派发，查清未决任务，再按原业务审批补登；迁移不会为任何账号新增权限。

### V87 同一应用的队列隔离

先迁移数据库并升级全部查询和执行实例，确认旧实例已退出，再由受限同步角色调用 publish_task_queues(project, tenant, app, revision, receipt, entries, agents)。未登记应用沿用原范围。首次修订为 1，之后逐次加一。每次提交完整 JSON 数组，entries 每行包含 task（工单 UUID）和 queue，最多十万行，每单一个队列。agents 每行包含 actor（登录映射）、revision（在职组织修订）和 queue，最多一万行，同人可跨队列。禁止直接改表或向公共角色授予函数执行权。

以项目锁原子替换。当前版同回执及相同内容（含数组顺序）重投不会再次产生 TASK_QUEUE_CHANGED。来源须永久保留各版回执并使用新 UUID。组织变更须重新登记队列。换版后旧游标、技能绑定、核查作业和执行许可须重新申请，未决预留按原流程对账。无归属、成员不匹配或空快照均不放行。紧急关闭可提交两个空数组，恢复需以新版本重发核准快照。不得删除登记行、降级读端或只恢复工单表，恢复开放前须核对权威目录和队列版本。

### W05.04 缺索引时的全应用回归

impact-replay 发现未知引用、边数差异、无历史、漏题、超过六层或一万边时，必须由独立登记方在 grant 指定 app 和 applicationRegression。后者包含 project、app、revision（正整数）、plan（原 impactPlan 的规范摘要）、count 和 cases（完整应用题号到 base、candidate 两侧真值的映射）。登记方须按同一应用与修订从权威题库导出，保留原计划真值、业务对照和全部已知引用。程序只能核对已登记清单，无法发现来源本身遗漏的未知题。

按完整题集重新固定输入摘要、检索预算和截至时间。缺全量登记、输入不等、超预算时不启动。正常完成补跑仍返回 HOLD（命令退出 1），核对 coverage.reasons、application 摘要、sourcePlan 和扩大后的 plan，修复原索引后重新登记。样例见 tests/impact_replay_cases.py 和 tests/expansion_cli.py。未连接外部事件流和正式题库。

### W07.06 运维只读核验

review-export 选择 diagnosis/1。独立 grant 要求 ops=true，费用另须 billing=true。diagnosis 只接受 intent（COST 或 LATENCY）、app 和 base、current。两窗登记 UTC 秒 start、end（左闭右开、等长且不重叠）、source、expected 和 snapshot（对应行数组规范摘要）。同一请求只能出现一次。见 tests/ops_diagnosis_cases.py。费用按应用、模型、用途、价卡拆出已计价的量差、均价差和组别进出，单位纳美元，分数不舍入。缺行或缺价返回 HOLD，仅核对已知部分。

跨度使用同一请求和追踪标识，微秒相对根请求起点，父在子前，根为 ROOT。按活跃阶段组合取并集，各窗分别返回最近秩 P95 和最慢样本的分段，未观测区间单列。空窗、缺采或有未解释时长返回 HOLD。报告无原请求号、自由文本或执行入口。独立登记方需核实采集覆盖、币种和来源权限。未接在线控制台和遥测服务。

### W07.07 保管侧事故交叉对照

review-export 的 incident-trial/1 要求独立 custodian、ops 和 billing 三项均为 true。试验前冻结 seed、同经验且不同自然人的两名值班员、独立裁决人、事故号、首因、可引用的事实值、工具和建议白名单。按 assignment 交换席位。试验后由独立记录方把事故号、侧别和整条观察组成数组，按规范摘要登记到 receipts，再固定 grant。每个事故须有两侧，拒绝删行、改时长和换人。见 tests/incident_trial_cases.py。

至少 30 起且覆盖费用、延迟、错误、回退、缓存才计算一千次按事故配对重采样的差值区间。首因命中不降，定位中位耗时至少减少两成，候选无错误建议才可能进入复核。无据引用、越权调用和自动处置任一出现，stopRequired 为真，应立即停用分析并调查。离线核验不会控制线上开关，不能证明外部轨迹没有漏录。样例为合成数据，未得出实际效率改善结论。

### V88 摘要与召回子账

受限会话服务以 advance_context 登记父操作、工单、私有主体、从 1 递增的修订，以及涵盖输入、用途和来源水位的摘要。新消息或来源变化必须先推进。reserve_context 以原修订、原摘要、SUMMARY 或 RECALL、试验、独立意图 UUID、实际请求摘要和费用上界原子登记子账，沿用 V67 三层预留。未知状态只查原意图，不换键重试。仅授受信服务相应函数权限，禁止向终端开放原表和跨主体视图。

按 V74 独立签发 SKILL_RUN 票并由执行者放行。先独立提交 settle_execution 核账，含作废结果的实际消耗。执行者再以原票、租约代际、结算回执及输出摘要调用 publish_context_result。STALE 丢弃结果，不撤销原账。取用前受信服务按项目、租户、父操作、主体、修订和意图精确重查 usable_context_result，并比对外部实际输出摘要。不得按扣费成功直接复用。回退原文仍需按当前授权、窗口及剩余预算重新核验。未启用模型出站。

### W10.01 与 W10.03 独立索引

review-export 的 page-index/1 从独立登记的 pageIndex 读取模型、空间、渲染器、维度、页面及区域摘要。查询向量按视图、模型、查询号和向量固定，页面条目按视图、模型和完整条目固定。整型向量非零，维度最多 4096，单次最多一万页。在内存按有权页面精确计算余弦名次，与文本倒数排名合并，最多回读两页。原图摘要和区域清单摘要均为小写 SHA-256。变更模型、渲染器或原件必须另建代际。该入口不生成嵌入，不授予回答或读取原图的权限。

relation-index/1 使用 relationIndex 固定视图、类型方向、节点、边、来源权限和逐来源清单。sources 仅收录选定时点与权限下有可见边的来源，以原件版本和片段的组合摘要为键，值为按升序排列的边摘要数组的规范摘要。多报、漏报、重复同一依据均拒绝。最多两跳、每点十边、全程五十边。超过上限保留证据并返回 HOLD。撤权后必须重建可见清单。两个入口均按次从冻结快照构建，不跨次缓存。格式见 tests/evidence_index_cases.py。

### W10.05 只读选址

review-export 的 placement/2 由独立 placementPlan 登记应用、请求号、审批、版本、站点优先级、主写权威、预算权威和每个站点代理快照的摘要。请求方仅提供请求号和站点快照。仅限全新请求，原请求已派发、会话或 KV 已绑定、未决或历史未知时只查单。预算未知、无仲裁、权威非活动或过期时无建议。其余按站点列出不合格原因，优先级、队龄升序，余量降序，最后按站点号。输出不允许派发。示例见 tests/experiment_cases.py。快照需由受限代理实际取证，离线预览不会切流。

### W10.06 共享权威库的独立隔离观察

同库实验的每个 DRAIN 后续阶段另需独立 observer 在 isolation_witness 写入与 clearance 匹配的证据。仅授 evidence、quorum、forward_ok、reverse_ok、old_writer_blocked、probe 列插入权，不授改写观察时间和身份的权限。探测必须发生在前一阶段生效后，保管方应立即登记原记录。当前测试按数据库接收后 30 秒失效，缺仲裁、单向控制通道、缺六类拒写凭据均不得推进。超时重新探测，禁止重用凭据。实际异地仍须由外部机制核实隔离，本实验未验证真实网络分区。

### W11 联合演练轨迹和验收覆盖

review-export 的 delivery-trace/1 按 tests/delivery_trace_cases.py 格式导入 J1–J8 各一组 CONTROL、SINGLE、COMBINED 及 MIGRATION。每轮不同业务键，每步独立回执，按 UTC 秒记录监控到达、当班确认、止损、对账、负例重验、批准与恢复。按审批规定填写 maxAckSeconds。迁移逐步核对兼容读取、影子对账、单写、实际流量、停用、未决可查和回退。保管方 traceApproval 按修订、环境、轮次名和整行组成数组登记规范摘要及期限。若存在未决、超时、关键判据失败或材料只有合成数据则 HOLD。该命令不触发演练，不变更生产。

delivery-audit 增加 coverageGaps。每个证据组至少需有效的非合成通过回执，六个维度继续分别检查正式目标环境。组内有失败仍按原优先级处理。演练轨迹须经独立保管方核对原始记录后再登记，命令不会生成签名或自动签结。

### W09.05–08 训练阶段和加载清单核验

review-export 的 training-custody/1 使用同级 checkpoint 的三臂双构建实物。另由保管方在 grant.custody 登记应用、任务、生产者、按样本摘要绑定的独立支持人、各阶段水位及凭据、派生物和按制品摘要登记的加载清单。PLAN、START、READ、CHECKPOINT、EVALUATE、REGISTER、PRELOAD 顺序固定。各次登记绑定应用、任务、冻结计划和阶段观察，逐来源核对用途、期限、支持证据、撤回标记和不倒退的水位。失权按依赖传播至适配器和缓存，输出待隔离对象，禁止用其他臂的通过覆盖撤回。

加载前核对有序分片、运行环境、评测登记和任务，重新读取实际文件，完成后再查授权及到期时间。格式见 tests/training_trial_cases.py。离线报告不授训练或加载权限。生产方仍须在各生效点执行权威查询和实际隔离，独立确认清理与重训。

### W09.03–04 单池停用和静态回退

单机专用推理池可配置 NEXUS_POOL_SNAPSHOT 指向受信本地普通文件。未配置的网关沿用原行为。该配置覆盖整台网关，不在多后端共享网关启用。由唯一受信采集账户周期执行 `python3 runtime/pool_snapshot.py policy.json /受控路径/pool.json`，网关须可读输出但请求方不得改写文件或目录。策略示例如下。

```json
{"epoch":1,"devices":["GPU-实际设备号"],"state":"ACTIVE","ttlSec":5,"floorMiB":2048,"tenantLimit":2}
```

设备号使用完整 NVIDIA UUID。按实测选择显存下限、每租户并发（1–7）、有效期和采样周期。后台另配 NEXUS_INTERACTIVE_RESERVE。状态切到 DRAIN 后停止新增，等待在途终态。恢复前递增代际，按新配置原子更新快照，禁止回放旧文件。设备集合不符、排队期间换代、显存不足、超期和遥测异常拒绝新请求。该机制是单进程准入限制，不能代替 GPU 硬隔离或跨实例租约。

review-export 的 pool-fallback/1 按 tests/engine_trial_cases.py 核对 STOP、DRAIN、STATIC、PROBE 的独立摘要、原在途清单、稳定版设备、新代际和完整窗口的实测有效完成量。任一未决、缺采、重复或低于容量要求均不得放量。命令不执行硬件切换。

### V89 路由资格取证

先迁移数据库，再升级网关。只有同时配置 NEXUS_DECISION_RECEIPTS=1 和 NEXUS_ROUTER_OBSERVATIONS=1 的持久回执会采集影子首因、自动与预留标记、特征版本、模型对和两侧价卡摘要、制品摘要及可选建议。建议不参与实际路由。关闭采集时仍先处理已有回执，未送达队列排空之前不要回退旧网关。旧回执不补推分类。

仅允许受信计量复核方按项目、节点、时间和策略修订读取 route_observation。缺决策、未计量、缺价和零金额须分开，known_nano 是原核算视图的纳美元金额。独立入口仍需提供策略前拒绝数。同题配对及开关两侧结果继续通过 route-coverage/2 核对。不从该视图外推未配对请求收益。

### W08.04 本地四臂执行

review-export 的 claim-sandbox/1 仅接受 local-extract/1 与 local-source/1，按 tests/claim_trial_cases.py 登记 LOW 问题、证据顺序、可信来源和字段。整批先检查五次生成、三次验证与四次检索的最坏预算。各臂从同一初态开始，验证器只看本题证据与主张，冲突保持争议，D 最多修正一次。每步重验授权。报告为合成计时与模拟费用，固定 HOLD，无外部调用、真实业务写入和发布能力。

### W05.08 只导入胜出编辑稿

使用 review-export 的 prompt-draft/1，按 prompt-experiment 同样格式登记和比较，仅当原模板有误、六类对照全部通过且费用与延迟达标才输出选中正文。退出 1 和 HOLD 为预期行为。使用可信登记方导出的完整 JSON，在控制台提示词版本页展开“用变量生成草稿”和“导入实验草稿”。父版本和正文须与当前项目一致。浏览器本地复核摘要、变量及保护段，确认后替换编辑模板，清空旧变量值。导入与载入旧版均不发送发布请求，仍需按原流程申请审批。摘要不能代替文件来源验真。仅在受信本机或安全上下文使用。

### W04.01 和 W04.03 独立退款接收端

runtime/refund_sink.sql 仅在独立测试库初始化。按 tests/refund_sink.py 分离草稿、审批与发送登录，按列授予插入权限，不直接授表更新和查询权。范围摘要由可信登记方绑定租户、分区、业务主体、制度、品类、条件与视图。支付时间采用 UTC 秒左闭右开，按台北时区自然日计日。原文、例外和定位由受信原件库保管。review_policy 按原件摘要双人核对，使用 READ COMMITTED，同范围重叠审批拒绝。

受限审批者先核订单、账本、制度与全部预期段，在 approval 一次性登记原交付号和逐段摘要。发送者把规范 UTF-8 字节提交 accept_part，调用方仅在接收事务提交成功后确认。空回执停止，状态未知先查原键。接收端的幂等记录只保留摘要与长度。withdraw 停止单次交付，withdraw_policy 永久停用指定制度及依赖它的后续分段。未接企业原件库和真实客户渠道，未对外发送任何消息。

### V90 跨日恢复放行

恢复前按一致性快照在来源侧调用 recovery_delta_digest(project, tenant, app)，独立保管并登记到 task_recovery.delta_digest。包括原位与日分区详情，顺序固定为来源、批次、页号。先恢复来源、页记录、全局增量与业务表，再逐日恢复详情，缺分区时不得跳过外键。增量来源未登记摘要、少页或摘要不符均不能从 SYNCHRONIZED 进入 VERIFIED。无增量的历史应用兼容原流程。只在隔离目标库执行，放行事务会锁定相关表防止并发导入。验证后仍须重发授权，不得恢复旧授权和队列策略。

### W03.03–04 连接上界与容量复核

按 tests/task_work.py 在隔离环境验证非特权登录及连接上限。线上、查单、导入、重建、分析使用不同登录。授权登记中需提供数据库总上限、其他用途保留量、实例数和滚动增加数，每个池登记单实例配置及实际角色上限。超上限不放量。禁止把每个实例的余量重复分配。

review-export 的 task-capacity/1 采用 tests/task_capacity_cases.py 的八组结构。每组至少三轮独立启动，先从采集源独立核实输入窗口、样本、计数及报警时钟，按轮登记摘要，再逐轮计算吞吐、计数差额、空间、页耗时、对照退化、积压、恢复与单点余量。合成、缺轮、计数漂移、未复原或断采检测超限均不能据此宣称达标。所有输出只读，不变更数据库配置。实测仍需按容量计划保留完整时长与实际启动记录。

### V91 实付冻结与追加更正

先用 task-portfolio 对账并排除所有费用差异。按应用与不可变的工单窗口版本，独立归档每一版原始分录、工时、汇率和分摊驱动，并计算 basis_pin。仅向受信核算登录授 prepare_task_charge，按 chargeAudit.revisions 顺序逐版登记。独立财务复核人用原件确认项目、应用、票号、核算摘要、原批摘要和累计纳美元金额，再以 freeze_task_charge 冻结。重投当前或历史版本不重复记账。前版未冻、前序批摘要不合或截止未推进均拒绝新版本。冲销和补收始终保留上版。原件不符保持待审并隔离，严禁直接写表或以聚合报表替代原件。未接正式财务系统。

### W02.01 跨窗口独立操作账

task-portfolio 需要操作核销时，在受限 grant 登记 operationPlan，分别固定 portfolio、operations 和 gateway 的规范摘要。数据的 ledger 含应用预登记的 operations 和网关独立发出的 gateway 两个数组。按 tests/task_portfolio_cases.py 绑定任务、操作、运行、步骤、尝试、父请求、用途、登记和派发时间。meter 为窗口用量行摘要。用原页面重建的最终步骤与两方账及业务送达凭据双向核对。缺单、孤立、父子不匹配及结果未知均不确认收益。当前针对根请求和一层子请求，未接真实跨仓事件生产者。

### V92 财务固定账期复核

升级会收紧工单价值汇总读取。上线前先停止旧版读取实例；旧实例直接查原表，无法执行新版校验。保留原账和授权，原 COST_READ 单独使用时将查不到汇总。只让受限复核账号登记 task_value_review，应用读取账号不应有该表的写权限。按目标应用、主体和授权版本获取 feature_grant.cost_stamp，使用 task_value_digest(快照行) 绑定具体账期、版本、正文和截止点。复核方从独立人员清单核实最小披露组人数，再核对历史版本、跨期和互补分组，登记凭据号、min_subjects、difference_safe 和有效上界。无依据不发回执，不能用工单数代替人数。

小于 5 人、差分风险未排除、过期、撤销、换版或正文变化均返回 404。无功能授权返回 403。停用时按凭据写 revoked_at，紧急停用可撤销 COST_READ；重授需重新复核。测试中的回执为模拟输入，尚需对接真实人员清单与复核发放方。仅适用于工单价值接口，普通账单和明细沿用原有项目权限。

### V93 工单运维诊断

在原项目 MONITOR 及中央裁剪范围内，授予 OPS_EXPLAIN。由权限方读取对应 feature_grant.ops_stamp 并向 task_ops_window 登记同一项目、租户、主体、应用、授权代际、节点和完整 UTC 秒区间，最长一天。每窗使用独立 receipt 和有限有效期。授权换代时重新审批；撤销窗口可删除该行，删除功能授权也会清除窗口。

使用 GET /admin/v1/projects/{p}/ops/task-diagnostics，参数 app、node、start、end 必须与批准值一致。左闭右开，只计入有工单请求绑定且未阻断的决策，返回 requests、failures（状态码至少 400）及 p95Millis，空窗延迟为空。不含账务、明细、请求正文或追踪号。节点整体运行情况仍由原监控入口提供。该接口不证明未绑定请求的完整性。

### V94 存储方凭据

V71 增加独立来源校验。先限制 public 模式建对象权限，再按项目、租户、应用、存储、所有者、独立数据库登录和截止时间登记 task_purge_issuer。这个登录只获 task_purge_source 的 INSERT，不授予审批、登记、复核或表修改权。清单封存后由对应存储适配器核实实际处置，直写 receipt_id、request_id、store、object_ref、object_revision、disposition、evidence_ref、recheck_at。数据库固定签发身份与时间。保留与清除各用独立凭据。

登记和结案均按原件逐字段比对。签发权到期禁止新签，既有证明保留。待结案的旧回执需要存储方逐项核实后补交；已结案历史不自动升级为已验真。原系统没有证据时保留阻断，禁止复制登记记录充当外仓证明。三登录试验只验证数据库信任边界，不能替代外仓实际处置及反查。

### V95 执行写权切换

先停 PAID 并排空旧执行者，冻结旧签发端。由独立管理登录向 execution_writer 登记项目、租户、应用、动作、专用工作登录、正整数 generation 和有限 valid_until。数据库读取该登录的本库 OID，恢复到另一库后须重新确认身份并换代。每个应用和动作仅一条当前授权。执行者无表写权限。V74 的签发列追加 writer_generation，必须指定当前代际；它独立于每次工作租约 epoch。

立即停写时按原 generation 作条件更新，递增 generation 并把 valid_until 设为当前时刻，变更行数必须为一。恢复或改派时再次递增并设置新期限。禁止删除重建、序号回退和预签未来票。执行放行和首次摘要提交都锁定并核对当前写权。未决占款继续用原键查单和结算，迁移前旧票不能新发或新交付。测试包含迁移前原票、同名登录重建、停写重开和放行后换代。该机制只覆盖本数据库，无法隔离独立旧主或供应商。未完成现场隔离前保持 PAID 关闭。

### V96 评测与影响评审分职

升级前暂停旧版评审和发布实例。原 impact_scope 的范围摘要仍由独立评测域确认。运行人按项目、租户、应用和当前组织修订取得 EVAL_RUN，评审人按同范围取得 REVIEW 及原 RELEASE 权限。评测登记方写入 impact_trial.run_stamps，按应用各提交一枚实际运行时的 feature_grant.impact_stamp，最多 256 个应用。必须来自完整影响清单，不能用登记时新授权替换旧授权。原材料无绑定、缺少授权或范围发生变化须重新评测，历史消费和已发布记录不改写。

摘要、投票和发布均核对全部登记应用。排除作者和任何执行人的自然人身份，账号别名不得自审。撤回评审授权后旧票不能发布，原键重授也需重开试验。缺授权的摘要返回 404，投票冲突返回 409，缺有效审批的发布返回 412。此检查不替代上游原件完整性、盲题下发及独立评测域授权。

<a id="direct-checks"></a>
## 11 项直接实施任务的复验方法

从仓库根目录按 [CI 脚本](../../scripts/ci)准备依赖并执行 `mvn -B -q package`。数据库测试需要本机 `initdb`、`postgres` 和 `psql`，使用临时库，必要时将前两者所在目录赋给 `NEXUS_TEST_PG_BIN`。下表的 Python 文件默认用 `python3 -B tests/文件名` 逐个执行。技能相关的两个文件用 `.local/skill-tools/bin/python`，浏览器在控制台依赖已安装后运行。每次压测单独运行并记录机器负载。

| 任务 | 入口 | 可复核的本地结果 |
|---|---|---|
| W01.03 | [reports.py](../../tests/reports.py)、[skill_jobs.py](../../tests/skill_jobs.py) | 7 个带幂等键的入口丢弃返回正文后重投，同体取原结果，异体冲突。问题登记与核查作业创建另测并发首投。按业务引用合计待投递与历史事件，技能提交首次产生事件，核查执行完成后可重查。 |
| W01.04 | [task_work.py](../../tests/task_work.py) | 五种操作各自模拟暂停、到期、两个会话竞争，只有新持有者可提交。另用技能和工作流测试核验旧租约失效。 |
| W02.02 | [task_page_replay.py](../../tests/task_page_replay.py) | 两进程竞争 500 行首块，501 行边界分别检查缺页、异值、丢弃成功结果和重投。数据库行数、修订及封口状态必须一致。 |
| W02.03 | [reports.py](../../tests/reports.py)、[task_projection_recovery.py](../../tests/task_projection_recovery.py) | 并发追加 4 条，旧快照遍历 11 个原键、新查询 15 个。对 250 个任务、7,500 条事件、25 次修复比对重建摘要和唯一键。 |
| W02.04 | `node nexus-console/check-tokens.mjs`、`NEXUS_TEST_BROWSER=bundled python3 -B tests/console_build.py` | [浏览器用例](../../nexus-console/task-value-test.mjs)中 2 秒和 5 秒步骤总跨度 6 秒，未翻完不报总跨度，晚到、跨租户及失权响应不得回填。 |
| W03.01 | [task_ingest_capacity.py](../../tests/task_ingest_capacity.py) 加 `--minutes 1`、[task_pressure_cases.py](../../tests/task_pressure_cases.py) | 默认规模下一个完整分钟发起 1,200、确认 600、重投 600、隔离 0、在途变化 0。每分钟按增量核对，断采与重置冻结报告。省略分钟参数仅核对终值。 |
| W05.07 | [prompt_experiment_cases.py](../../tests/prompt_experiment_cases.py) | 生成到选稿核对摘要、变量、两名评审身份及六类金额与币种行为。伪造或漂移不得选用，胜出草稿仍为 HOLD。 |
| W06.01 | [sdk_packages.py](../../tests/sdk_packages.py)、[sdk_contract.py](../../tests/sdk_contract.py) | Java、Python、TypeScript 制品分别在空工程安装，回环校验旧版、未知能力、版本冲突和支持的调用。 |
| W06.05 | [tool_receipts.py](../../tests/tool_receipts.py)、[agent_runtime.py](../../tests/agent_runtime.py) | 环、无进展、超预算及重复意图被阻断，三读竞争两槽，失租后旧提交无效，未决原号查单。独立重置三轮。 |
| W07.05 | [bound_skills.py](../../tests/bound_skills.py)、[skill_jobs.py](../../tests/skill_jobs.py) | 11 个技能各 4 格，另测超时、内存分配失败、超大输出、日志和临时目录回收，覆盖 11 个隔离进程入口。 |
| W08.01 | [route_audit_cases.py](../../tests/route_audit_cases.py)、`(cd gateway && go test -race ./...)` | 12 种首因逐段核对，早拒、缺价、漏计量和未配对分别保留，禁止将已配对收益外推到全部请求。 |

**验证范围**　丢响应通过关闭 HTTP 正文或丢弃成功子进程结果模拟。网络分区、生产隔离池限额、真实模型账单、自然人复核和外部应用仍需独立验证。工作流验证使用全新应用库。[agent.sql](../../sdk/application/agent.sql) 是建库脚本，既有宿主应先在副本核对历史重复意图并迁移 `seal_run` 的定义，保留权限和回退版本。不要在已有数据的库直接重跑建库脚本。

<a id="specialty-runtime"></a>
## 八项专项的首批实施与复验

与[设计编号](delivery/specialties/README.md)对照。下列单独列出的 SQL 是对应宿主库的一次性安装脚本。只在空白隔离库预演，不可整批导入控制库或在既有业务库重复执行。控制库随应用升级只执行 Flyway 迁移。服务登录不得拥有表、切换会话身份或直接修改回执。由部署方分别授予 schema 使用权、指定函数执行权和确有必要的列级插入权限。测试中的管理员仅建立夹具。

| 分册 | 可以复现的行为 | 测试文件，位于 tests 下 |
|---|---|---|
| D01 | [控制面入口清单](../../control/src/main/resources/route-policy.txt)随 Web 启动双向比对。主网关拒绝未知模板和工作节点操作。保留原业务权限与字段约束。V97 见下文 | reports.py、business_gateway.py、task_purge.py，另在 gateway 下运行 go test -race ./... |
| D02 | [切读控制库](../../runtime/projection_switch.sql)按两个连续批次的独立摘要切读。回退提升代际。同一批重放不算两轮。跨窗账本拒绝子请求先于父请求派发 | specialty_boundaries.py、task_portfolio_cases.py |
| D03 | [五池预算](../../runtime/pool_admission.sql)按物理库和每次启动计数，失联和旧版继续占用。技能子进程实际尝试文件、回环及派生进程访问 | pool_admission.py、task_capacity_cases.py、bound_skills.py |
| D04 | [退款接收端](../../runtime/refund_sink.sql)支持原号核对最后确认序号。安装[写权联锁](../../runtime/refund_site.sql)后新审批绑定站点代际 | refund_sink.py、refund_policy.py、refund_delivery_cases.py |
| D05 | [盲题库](../../runtime/blind_package.sql)仅接受别名和题面引用。重投返回原领取号，作废后旧票不可读。四臂本地执行校验全批任务字段及次序 | specialty_boundaries.py、quality_trial_cases.py、claim_trial_cases.py |
| D06 | [记忆库](../../gateway/sessionmemory/schema.sql)核对冷恢复全量清单与删除序列。缺少依赖、授权换代或墓碑不完整拒绝重新开放召回 | session_memory.py |
| D07 | 先安装 [model_registry.sql](../../runtime/model_registry.sql)，再安装 [device_slots.sql](../../runtime/device_slots.sql)。核对候选、用途、设备代际、健康期限、后台与交互额度。实物校验拒绝硬链接并复核文件身份 | model_registry.py、engine_trial_cases.py、training_trial_cases.py |
| D08 | [写权权威](../../runtime/site_authority.sql)拒绝未来时间的观察和不完整的写点集合。新增 delivery-trace/2，逐节点检查灰度与回退 | site_authority.py、site_roundtrip.py、delivery_trace_cases.py |

### 接线及停用条件

- **删除反查**　[V97](../../control/src/main/resources/db/migration/V97__purge_probe.sql) 默认无启用范围。经批准登记 task_probe_policy 后，SEAL 冻结该应用的有效秒数。独立 VERIFY 登录逐个反查原键、别名和派生查询，把原 PURGED 回执编号、真实观察时刻、外部凭据号及全部不可见结果插入 task_purge_probe，只授予 receipt_id、observed_at、proof、absent 四列。最后一次反查必须由结案人完成且尚未过期。保留待到期回执不能核销。撤下策略仅影响未来封口。已结案后发现复现须重新隔离并单独登记事故。
- **投影**　封口方按范围维护 head，连续推进批号，冻结两侧构建、授权与删除屏障摘要以及本批来源向量。两个独立登录按相同规范排序后计算全量业务键、记录摘要和正反查询结果的组合摘要，分别调用 observe。审批人按旧代、目标、冻结摘要、封口和命令号调用 switch_read。返回空表示未切换，历史命令返回原代际。change_log 仅供宿主消费，应用读路由与游标失效仍需接入，未接入时保持原读库。
- **连接和设备**　连接计划按 online、lookup、import、repair、analysis 顺序填五项。实例启动前 admit，核实数据库连接清零后由独立登录 close_instance。设备准入须另有 device_access。reserve_slot 返回 RESERVED 才可进入下一步授权，LOOKUP_ONLY 仅查原号。失联、超时都保留占用，由独立观察方确认清退后 release_slot。停用设 draining，所有占用核销且健康证据有效后才能以更高代际恢复。禁止用计数代替真实设备、登录和显存观测。
- **退款和站点**　同库先装 site_authority.sql 与 refund_sink.sql，再安装 refund_site.sql。政策 partition_ref 必须对应同一个写权分区。历史审批无写代，不自动补签。收据未知时由原发送登录调用 last_confirmed，参数为交付号和原审批摘要。空表示身份或绑定不匹配，零表示尚未收到任何段。停用先停止发放并冻结写权，保留查单路径。
- **盲题**　由保管人将 blind_review.seal 输出的 run 数组登记到 questions，另填 run、seal、reader、lease、expires。领取人以原运行号、租约和摘要调用 claim，再以原运行号、租约、领取号调用 read_questions。保管登录通过 invalidate 永久停发。保管人必须校验题面引用确实指向已脱敏内容，账号与自然人的映射、目录撤权推送仍依赖上游。
- **记忆恢复**　独立保管方在冻结原库上取得 memory_restore_digest 和 memory_deletions。恢复副本禁止用户入口、召回、回源和模型调用。补齐原件后，由专属恢复登录在确认外部主体仍同意召回时调用 memory_restore_open，传范围、授权代际、删除水位、删除摘要、原库清单摘要。仅返回真才能进入首读验证。该操作持表级共享锁，只在隔离副本进行。失配保持隔离，禁止用副本自身生成放行摘要。
- **演练**　保留 delivery-trace/1。新版导入 data.trace 和 data.observations，授权中 migrationApproval.trace 沿用原 25 轮审批。另冻结节点清单、两个版本的构建、快照、路由及授权代际、每节点最少样本与观测秒数。保管人核实实测回执后绑定 observationDigest。按 [测试样例](../../tests/delivery_trace_cases.py) 区分 pilot 和 fallback，逐请求核对实际命中、零业务写及费用。输出 releaseAllowed 始终为假。

<a id="gpt-specialties"></a>
## D04 至 D08 的 GPT 实测与重放

2026-12-30，使用合成题面、本地临时控制面和 PostgreSQL，经 Go 网关调用 GPT。最终批次收到 21 次真实成功响应，另有 1 次本地注入。两项目按请求号核对的用量、费用与日账一致。结论为 **HOLD**。本批只覆盖下列场景，原有现场审批、盲测和发布条件保持有效。

### 结果与限制

- **D04**　固定服装订单第 10 天申请退货。按付款时间在政策切换前一秒和切换时分别选中 7 天与 14 天版本。检索候选来自合成夹具，实际执行政策筛选、补检与证据核验。首次两题判断均正确，引用都误用了事实值。指定引用必须是来源 ID 后，单项复测和最终批次均为 2/2，类别、期限和例外逐字段匹配。无适用政策直接转人工。尚未测真实语料库召回率。
- **D05**　mini 生成，完整版按证据核验。题面一给出正确的 14 天，题面二植入过期的 7 天。两题的独立真值均为 14 天。判分读取冻结回执，规则和真值未随题面发送。错误来源使生成和核验同时出错，修复一次仍给出 7 天。同系列核验不能充当独立真值。两题均未观察到相对规则臂的新增解题收益，不能据此估计线上误放率。
- **D06**　实际执行提议、确认、纠正、删除并检查删除标记。每轮仅注入当前授权引用对应的值，三次回答依次为 VIOLET、AMBER、UNKNOWN。未把历史对话重新发给模型。携带旧聊天记录、缓存副本和供应商侧留存仍需分别验证。
- **D08**　独立业务对照凭证缺失时，10% GPT 灰度申请返回 412，修订仍为 2。两个隔离项目各自使用初始路由。完整版探针返回 OK，本地传输层注入 503 后网关返回 502，脚本切至 mini 做新的只读探针并收到 OK。失败记录用量及费用为空，日账保留一笔未决。另用 mock 项目按密钥分桶，向真实控制面提交合成事件，前四笔两败未回退，第五笔达到三败后自动从修订 2 回到稳定模型并生成修订 3，重复投递未二次回退。尚未证明同项目 GPT 灰度自动降级，也未变更线上流量。

| D05 处理方式 | 接受 | 正确解决 | 错误放行 | 估算美元 |
|---|---:|---:|---:|---:|
| A 仅生成 | 2 | 1 | 1 | 0.0000656 |
| B 生成加规则 | 1 | 1 | 0 | 0.0000656 |
| C 再加模型核验 | 1 | 1 | 0 | 0.0006256 |
| D 至多修复并复核一次 | 1 | 1 | 0 | 0.0009492 |

D07 的延迟从客户端发送本地网关请求计至完整响应读完，按排序后向上取整的分位位置取值。仅计真实成功请求。题型与角色不同，不能直接比较模型快慢或推导并发容量。质量按上述各场景单独判定。

| 模型 | 成功 | P50 毫秒 | P95 毫秒 | 输入 Token | 输出 Token | 估算美元 |
|---|---:|---:|---:|---:|---:|---:|
| gpt-4.1-mini | 15 | 1542 | 2403 | 988 | 97 | 0.0005504 |
| gpt-4.1 | 6 | 1438 | 1752 | 450 | 66 | 0.0014280 |

最终批次 0.0019784 美元已包含四臂开销。首次 21 次调用 0.0019592 美元，因未决注入费用不能按零处理而中止对账，引用复测 2 次 0.000188 美元。三批共 44 次，按项目登记单价估算 0.0041256 美元，实际结算以供应商账单为准。

### 离线验收和重新取样

从仓库根目录执行。先按 scripts/ci 配置 NEXUS_TEST_PG_BIN 指向含 initdb 和 postgres 的目录，确保 psql 可用。控制面演练需先执行 `mvn -B -q package`，网关试验还需要 Go。下面命令均不调用供应商。

```bash
python3 -B tests/gpt_specialty_cases.py
python3 -B tests/gpt_replay.py tests/gpt_specialty_fixture.jsonl --sha256 fb837c96cae0c2359fc443c8b88eefeb34203a6a6a66aa3bfbbdb30c8392a62b
python3 -B tests/gpt_rollback.py
python3 -B tests/gpt_specialties.py
```

[冻结回执](../../tests/gpt_specialty_fixture.jsonl)已将请求和意图编号替换为顺序别名。原始最终批次 SHA-256 为 `a21c10e53aef6a740bdee0617a9672a4a0c7217cc78b050f3f64b8ff4a89ff11`。重放从题面和数据库重新构造输入，校验请求顺序、输出、核算和判分。摘要用于核对文件一致性，不能替代独立签结。CI 仅运行离线回归与 mock 回退。

仅在允许计费且已安全注入 OPENAI_API_KEY 时执行 `python3 -B tests/gpt_specialties.py --openai`。追加 `--policy-only` 仅重测 D04。每项目日预算 0.025 美元，每次最多输出 160 Token，每轮最多 24 个意图。完整批次可用上面的重放工具和独立留存的摘要复核。单项或中断记录单独保留。若只有 START 而缺少结算，先用 .local 中原始记录核账。重启会创建新意图并可能再次计费。不要将原始记录或密钥提交到仓库。

<a id="field-checks"></a>
## 18 项真实环境联验

以下命令只用本地合成材料，不需要模型密钥、业务库或 GPU。第一条验证错误输入会被拦截。第二条运行全部示例，向全新目录写入 [18 项采集表及示例](../../tests/field_kit.py)。省略 `--export` 时只在临时目录自测。已存在的目录不会被覆盖。

```bash
python3 -B tests/field_trial_cases.py
python3 -B tests/field_kit.py --export .local/field-kit
```

先打开生成的 README.md。18 项共 24 组，W08.05 分两组，W09.02 分六组。每个 `record.json` 从 [原工作包](delivery/BACKLOG.csv) 读取责任角色、依赖、风险和完成判据。按现场案例、轮次、并发档位分别复制，初始状态为 NOT_RUN。保留异常、慢轮和重跑历史。缺前提时按[验收规则](delivery/OPERATIONS.md#accept)记录提供方、缺项、停用范围和解除条件。原始单据、密钥和金标留在各自批准的环境内。

1. 保管人按 `grant.example.json` 的结构事先冻结范围、版本、样本、分母和停止条件。表中带 * 的八类使用 [fieldPlan](../../scripts/field_trials.py)，其余沿用各领域原登记。所有示例均为合成材料，即使字段模拟 REAL，示例登记也已禁用且过期。不得改开关续用。保管材料不能发给模型、执行者或参试人员。
2. 获批后由各环境导出与 `input.example.json` 同结构的受限观察。跨系统按原业务键对账。保管人独立核验来源、完整性和执行人身份，核对行级绑定，按最终输入文件的原始字节登记 inputDigest。内层 planDigest 等使用仓内 `digest` 对规范 JSON 计算。授权文件的 SHA-256 从独立渠道取得。
3. 在保管侧运行下列命令。退出 0 可交人工复核，1 保持 HOLD，2 表示材料或授权无效。所有结果均为 `releaseAllowed=false`。自测中的合成容量、小样本模型对照、共同错答及空验收单预期为 HOLD。

```bash
scripts/nexus review-export "$INPUT" --grant "$GRANT" --pin "$APPROVAL_SHA256" --project "$PROJECT"
```

| 编号 | kind | 现场执行和交叉核对 |
|---|---|---|
| W03.04 | `task-capacity/1` | 目标拓扑独占窗口，capacityPlan.environment 取 ISOLATED。C1–C8 至少三次独立启动，留存混合负载、积压、恢复和告警原始曲线。 |
| W04.06 | `quality-trial` | 授权样本分题族，保管侧隔离校准与盲集。独立抽查漏报，按两侧的补检、误拒、无依据、复发和每解决费用核分母。 |
| W05.08 | `prompt-rollback/1` * | 六类金额和币种用例重算候选，独立登记隔离演练批准。两节点分别导出失败、恢复及重读的版本和回执，未批准发布、生产发布均须为零。 |
| W06.02 | `sdk-upgrade/1` * | 三个真实消费仓各固定提交和新旧包摘要。旧端新网关、新端新网关、新端旧网关、旧端旧网关依次测普通、流式、流中断、丢响应、发送前拒绝。共 60 条。规范语义摘要剔除请求号和密钥，中断与丢响应沿原号查单。 |
| W06.07 | `agent-reset/1` * | 独立订单域对 13 个场景各重置至少三轮。读和拒绝零写，合法写一次。核对原号、答复、领域终态、重复派发、实扣次数及金额。丢响应与未决重规划须先观察到待核，再按原号核销。 |
| W07.07 | `incident-trial/1` | 至少 30 起独立封存事故，覆盖五类意图。两个同资历席位交叉分配，第三人裁决。无依据、越权或自动处置须停用。 |
| W08.02 | `route-coverage/2` | 固定真实型号、价卡和金标，对齐分段入口、决策、计量和配对。报告非劣效区间、关键错误、覆盖和成本，未知价格不填零。 |
| W08.03 | `shadow-pair/1` * | 另运行 `python3 -B tests/router_parity.py`。两节点同制品，分别冻结分段请求号与题目摘要。各节点须有实测调用，按请求比较开关前后路由、出站、输入输出及扣费，差异为零。 |
| W08.05 | `claim-trial` | 独立金标与价值基线下复算四臂，另测共享错误依据。共同误判或净增不足不得扩大。 |
| W09.01 | `device-window/1` * | 获准设备运行 `python3 runtime/device_sample.py --samples 120 --period-ms 1000`，按窗口调整采样数。逐行 JSON 转为 points 数组，到达时间相对 startUs，采样点与边界用同一启动周期的单调微秒。断采、漂移不算成本。 |
| W09.02 | `engine-trial` | 按[压力矩阵](delivery/MODELS.md#a15)逐档测六因素及混合负载。每档至少三轮交替、每轮至少 100 个有效计时，核对双池、有效吞吐和最差租户。六份模板只示范一个混合档。 |
| W09.07 | `training-trial` | 训练前另核七阶段许可、预算及独立评测。三臂各两次构建，实物放在授权文件同级 checkpoint 下，核对保留集遗忘、重建和全部费用。 |
| W09.08 | `model-withdrawal/1` * | 从撤回前的独立清单按父子顺序列全受影响制品及缓存。撤回后核验拒载、零驻留、零缓存命中。按同批任务的基线费减候选费和额外运营费复算回收量，不重读已撤权的实物。 |
| W10.02 | `page-rebuild/1` * | 真实视觉模型与双评页图做三臂对照。对指定页分别收集撤权后与重建后探针，核验索引代际推进、权限不倒退、无旧页输出和邻页可读。 |
| W10.04 | `trace-trial` | 现场使用 `tracePlan.observedGraph=true`，分别提交 B1 和 R 的直接、文本及图服务真实返回路径摘要。逐跳授权后再对独立金标核漏召和误扩散。旧回放默认重算可达路径，不能证明服务实际返回。 |
| W10.07 | `site-restore/1` * | 独立故障域断源，保管人核对 13 类存储、删除和撤权、合法首读、拒绝回源、RTO、RPO、无缺失及满载时限。 |
| W10.08 | `site-roundtrip` | 回迁另行批准。两程重查写代、反向日志和首写，旧主复活、预算断开、二次故障和回迁中断时禁止新写、重扣和回源。 |
| W11.03 | `delivery-audit` | 保管人将 296 组占位断言拆为具体案例，用 observation.template.json 逐行登记，按运行号另签逐行摘要和期限。W09.01、02 要求 HARDWARE，W10.07、08 要求 OFFSITE。复核人另抽六类原始记录，结合 J1–J8 和迁移演练查漏。 |

**签结边界**　record.json 只用于采集。独立复核人将冻结的 expected、版本与范围绑定到 acceptancePlan.cases，再将实际值和原始证据引用登记到 observations。逐行审批和整包摘要沿用[验收测试](../../tests/delivery_audit_cases.py)。未跑时不填观测，不能把 24 份示例当作 296 组的通过证据。工具能核对输入一致性和部分别名，外部环境真实性、清单完整性及自然人身份仍由独立方核实。
