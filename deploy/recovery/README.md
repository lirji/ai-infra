# 本机 PostgreSQL 物理备份和恢复

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

适用于已切换至 Patroni 的 Docker 备用业务库。使用已有复制身份连接本机主库代理，备份卷仅供备份服务和离线恢复使用。包含数据库记录、身份和复制配置，按敏感数据保护。不要分享该卷或上传至 Git。向量库、Vault、etcd 和其他服务卷不在备份范围内。

```sh
bash deploy/recovery/setup
python3 tests/recovery_retention.py
python3 tests/state_runtime.py
bash deploy/recovery/drill
```

- 首次立即执行 pg_basebackup，此后每 24 小时生成一次。pg_verifybackup 校验文件与 WAL 后才标记可用。本机默认保留最近三份已校验基线。第四份成功后，仅删除早于保留基线最小起点的完整 WAL，保留时间线历史和未完成段。
- pg_receivewal 连续异步接收 WAL，不使用永久复制槽。服务中断过久时主库可能回收所需 WAL。检查 pg_stat_replication、容器日志及归档连续性。出现缺段时保护旧卷，重新建立基线并重跑演练。恢复脚本只读取完整段，最新 partial 段不计入可恢复时间。不能据此承诺零丢失。
- Prometheus 检查 26 小时未更新、接收进程消失、剩余空间不足 5 GiB 以及采集失败。日常运行 scripts/docker-openai verify 另检查复制状态和落后字节量。进程存活不能证明归档可恢复。
- drill 在 postgres 管理库创建随机空模式，在读取服务器时间后删除它，再切换 WAL。使用只读归档和无网络临时容器，将基线恢复到该时间。必须完成提升、找回标记且能查询业务项目。恢复容器及匿名数据卷随退出清理，原业务库不回滚。
- 真实事故先保护当前数据和归档，选取目标时间之前完成的基线。在断网新卷按 restore 脚本设置 recovery_target_time 并检查目标时间、项目和账本。脚本中的标记仅用于演练。V26 起恢复库可能含回档前的活动会话，切换前应在确认隔离且获授权的恢复库清空 console_session 并核对行数为零。核实账单、撤销记录、删除请求和外部事件后才能另行决定切换。禁止在原数据目录直接恢复。该卷与主库同宿主机，无异地容灾能力。
