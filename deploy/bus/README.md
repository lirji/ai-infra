# 本机运营事件通道

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

本机 Docker 实例完成 deploy/state 切换且监控正常时，在仓库根目录运行以下命令。

```sh
bash deploy/bus/setup
bash deploy/bus/drill
scripts/docker-openai verify
```

首次安装在已有 PostgreSQL 主库设置独立投递角色和 nexus_bus 模式，短暂获取 event_history 表锁，等待超过 3 秒会回滚。重跑安装会按项目和序号补齐历史。保留 .local/event-bus、.local/docker-secrets 下的 bus-db、bus-token、nats-conf 与 events 卷。监控通过本机生成的 deploy/docker/monitoring/local-bus-active.json 发现目标。重新部署已有实例用 scripts/docker-openai build 和 up。

运营事件从 event_outbox 经原有中继落入 event_history，同一事务插入投递记录。消息只含项目号、序号和主题。NEXUS_OPS 使用文件存储，保留上限为 7 天或 128 MiB，先到者为准。默认单副本，启用 deploy/quorum 后使用三个副本。流不承担账务或审计存档。回执表示独立持久订阅 receipts 已消费，不能代替其他下游业务的完成证明。

- 发布时逐条领取，每轮 8 至 64 条，满轮继续读取。空轮在 50 毫秒到 1 秒之间逐级退避，并加入抖动。四条消费连接与发布、采样连接独立。最多保留 64 条未确认消息，同一项目按当前订阅的实际交付顺序串行提交，其他项目可以跨批次并行。SQL 流水号的分配和事务提交顺序可能不同，断线重投或补录均按原业务号去重。
- 领取后首次等待 10 秒，之后指数退避至最多 120 秒。第 8 次领取后仍未收件且租约过期，保留原记录并停止自动发布，计入 nexus_bus_dead_letters。迟到的有效回执仍可关闭该记录。30 秒内流按消息 ID 去重，跨窗口由数据库条件更新保证首次收件时间不变。消费为至少一次，新增订阅需自行按项目与序号去重。
- 断开时 PostgreSQL 继续累积，恢复后自动重试。Prometheus 检查 nexus_bus_connected、nexus_bus_pending、nexus_bus_oldest_seconds。长期积压时检查下列指标、数据库复制和卷容量。已收件行随审计数据保留，需关注表增长。
- 暂停时只停止 nexus-openai-event-bridge-1，再停止 nexus-openai-jetstream-1。保留触发器及投递表以便恢复。重启先启动 JetStream，再启动事件服务，确认待收件清零。丢失流后仅未收件行自动重发。
- drill 使用随机独立数据库与 1 MiB 临时流，结束时清理。测试不写业务历史、不涉及模型调用。使用前确认 Docker 上下文为本机 desktop-linux。

## 延迟和背压

指标由现有 event-bridge 目标每五秒采集。用 `nexus_bus_inflight` 和 `nexus_bus_high_water` 对照 64 条上限。长时间排队时每三秒延长 JetStream 的交付期限，最终 ACK 只在数据库提交后发送。消费失败中断本轮并释放连接，持久订阅会重投。断开数据库、提交后断开消息连接、跨批次锁住一个项目、排空 160 条消息的演练均由 drill 在隔离库验证。

|nexus_bus_stage_seconds 阶段|测量边界|
|---|---|
|queue|数据库入队至本次成功发布的领取，包含之前失败后的退避|
|publish|发布调用至服务端确认，以进程单调时钟计时|
|delivery|流内首次写入时间至消费端收到首次提交结果，跨主机存在时钟偏差。负值计入 clock_skew_total，不进入直方图|
|commit|本地消费条件更新至收到数据库提交结果，仅计首次收件|
|ack|发出消费确认至收到服务端回应，包括已收件消息重投|

条件更新零行时再次读取同一项目和序号。仅主题匹配且已有收件时间的消息按重复确认，计入 `nexus_bus_duplicates_total`。无记录或还未提交时延迟重投，退避上限 60 秒，计入 `nexus_bus_deferred_total`。主题冲突、跨项目和格式错误会终止该条消息并计入 `nexus_bus_rejected_total`，不会写入成功确认直方图。数据库读取异常保留未确认状态。

各阶段有重叠，分位数不能相加。策略的实际生效另看控制面 `nexus_policy_apply_seconds`，其起点为写入策略版本，终点为网关首次确认该版本。查看有样本的阶段 P95 可使用以下查询。

```promql
histogram_quantile(0.95, sum by (le, stage) (rate(nexus_bus_stage_seconds_bucket[5m])))
```

检查死信时按项目号、序号和主题核对 event_history 与 delivery。排除订阅或容量问题后，数据库维护者可用以下参数化语句逐条恢复，仅处理仍未确认且租约已到期的记录。恢复前留存原领取次数及处置记录，影响行数应为 1。不要删除原事件或回滚已确认收件时间。

```sql
update nexus_bus.delivery d set attempts=0,retry_after=now()
where d.project=$1 and d.seq=$2 and d.consumed is null and d.attempts>=8
  and d.retry_after<=now() and exists (
    select from public.event_history h where (h.project,h.seq,h.topic)=(d.project,d.seq,d.topic)
  );
```
