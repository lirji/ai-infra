# 本机运营事件通道

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

已有 Docker 备用实例完成 deploy/state 切换且监控正常时，在仓库根目录运行以下命令。

```sh
bash deploy/bus/setup
bash deploy/bus/drill
scripts/docker-openai verify
```

首次安装在已有 PostgreSQL 主库设置独立投递角色和 nexus_bus 模式，短暂获取 event_history 表锁，等待超过 3 秒会回滚。重跑安装会按项目和序号补齐历史。保留 .local/event-bus、.local/docker-secrets 下的 bus-db、bus-token、nats-conf 与 events 卷。监控通过本机生成的 deploy/docker/monitoring/local-bus-active.json 发现目标。重新部署已有实例用 scripts/docker-openai build 和 up。

运营事件从 event_outbox 经原有中继落入 event_history，同一事务插入投递记录。消息只含项目号、序号和主题。NEXUS_OPS 使用文件存储，保留上限为 7 天或 128 MiB，先到者为准。单机单副本，不承担账务或审计存档。回执表示独立持久订阅 receipts 已消费，不能代替其他下游业务的完成证明。

- 逐条领取，首次等待 10 秒，之后指数退避至最多 120 秒。第 8 次领取后仍未收件且租约过期，保留原记录并停止自动发布，计入 nexus_bus_dead_letters。迟到的有效回执仍可关闭该记录。30 秒内流按消息 ID 去重，跨窗口由数据库条件更新保证首次收件时间不变。消费为至少一次，新增订阅需自行按项目与序号去重。
- 断开时 PostgreSQL 继续累积，恢复后自动重试。Prometheus 检查 nexus_bus_connected、nexus_bus_pending、nexus_bus_oldest_seconds。长期积压时检查服务日志、数据库复制和卷容量。已收件行随审计数据保留，需关注表增长。
- 暂停时只停止 nexus-openai-event-bridge-1，再停止 nexus-openai-jetstream-1。保留触发器及投递表以便恢复。重启先启动 JetStream，再启动事件服务，确认待收件清零。丢失流后仅未收件行自动重发。
- drill 使用随机独立数据库与 1 MiB 临时流，结束时清理。测试不写业务历史、不涉及模型调用。使用前确认 Docker 上下文为本机 desktop-linux。

检查死信时按项目号、序号和主题核对 event_history 与 delivery。排除订阅或容量问题后，数据库维护者可用以下参数化语句逐条恢复，仅处理仍未确认且租约已到期的记录。恢复前留存原领取次数及处置记录，影响行数应为 1。不要删除原事件或回滚已确认收件时间。

```sql
update nexus_bus.delivery d set attempts=0,retry_after=now()
where d.project=$1 and d.seq=$2 and d.consumed is null and d.attempts>=8
  and d.retry_after<=now() and exists (
    select from public.event_history h where (h.project,h.seq,h.topic)=(d.project,d.seq,d.topic)
  );
```
