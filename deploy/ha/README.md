# PostgreSQL 16 主库故障演练

在项目根目录运行以下命令。

```sh
docker build -t nexus-local/patroni:16 deploy/ha
bash deploy/ha/drill
```

每次生成独立项目名、认证材料、内部网络和临时数据库。默认网段 10.219.96.0/28，可用 DRILL_NETWORK 覆盖。不会挂载工作区数据库卷。确认同步复制后终止首个实例，等第二个实例接管并验证写入，最后重启首个实例检查追平。退出时清理本轮创建的容器、网络和匿名卷。

本次演练为单机、单 etcd、双 PostgreSQL 实例。实测 28 秒包含终止、等待选主、重连和写入验证。仅证明该场景保留了已确认的验证记录。正式环境还需要多故障域、仲裁、应用连接切换、备份恢复演练及迁移窗口。未变更现有主库拓扑。

演练在 PG 同步复制和 etcd 候选资格都确认后才终止主节点。默认 20 秒租约与原工作区一致。可在隔离试验中通过 `DRILL_TTL=15 bash deploy/ha/drill` 比较更短租约，评估误切换风险后再决定是否调整长期环境。用 `bash deploy/state/isolated-cache-drill` 创建无外部网络的 Redis 双实例与三个 Sentinel，验证原有客户端重新发现、读取原值和写入新值。
