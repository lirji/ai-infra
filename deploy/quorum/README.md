# 本机 JetStream 三副本

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

适用于 deploy/bus 已部署且没有已消费历史、原流为空、仅有默认订阅的本机备用实例。升级前检查磁盘余量及主库健康。初次切换时只暂停事件桥。尚未投递的运营记录保留在 PostgreSQL 中。发现已有历史时脚本停止切换并重新启动原桥，需另行规划保留原始消息和订阅位置的迁移。

```sh
bash deploy/quorum/setup
bash deploy/quorum/drill
bash deploy/bus/drill
scripts/docker-openai verify
```

三个服务器使用独立卷和回环端口，共用现有网络空间。集群路由密码与客户端令牌分离。保留 .local/quorum、.local/docker-secrets 内的 quorum.json、js1 至 js3、bus-route 及原有事件凭据。不要将生成配置提交入库。业务流和持久订阅以三个副本运行，任意两个在线且同步时可继续投递。只能抵御单进程或单卷故障，不能覆盖宿主机、共享网络或磁盘故障。

故障演练在独立流产生两条测试消息，期间会停止一台服务器。先检查副本数为 3，确认没有其他演练。脚本停掉测试流主节点后读取原消息并发布新消息，再恢复服务器，待副本追平后删除测试流。若演练被强制中止，检查 js1、js2、js3 和 DRILL_ 前缀残留。恢复原容器及卷，确认数据完整后再处理临时流。

当 nexus_bus_current_replicas 低于 3 时停止滚动发布，查看各节点路由、存储空间和当前主节点。不要重建剩余节点或切回已离线的单副本卷。若事件桥停止，先恢复副本，再检查 nexus_bus_connected、nexus_bus_pending 以及最老未收件时间。升级验证后可停止删除旧 jetstream 容器，保留原卷。

Docker 控制台进入「可观测中心 → 服务目标 → 平台运维」，打开统一运维看板。Grafana 使用独立登录。日志中 TraceID 可查看 Tempo 链路。备份面板只反映最近基线和接收进程状态，不能替代恢复演练。
