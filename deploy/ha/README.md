# PostgreSQL 16 主库故障演练

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

在项目根目录运行以下命令。

```sh
bash deploy/state/build
bash deploy/ha/drill
```

每次生成独立项目名、认证材料、内部网络和临时数据库。默认网段 10.219.96.0/28，可用 DRILL_NETWORK 覆盖。不会挂载工作区数据库卷。确认同步复制后终止首个实例，等第二个实例接管并验证写入，最后重启首个实例检查追平。退出时清理本轮创建的容器、网络和匿名卷。

演练使用单机、单 etcd、两个 PostgreSQL 和一个 HAProxy。默认在隔离网络内采用工作区的共享回环端口和 deploy/state/proxy.cfg。要求 PostgreSQL 同步复制与 etcd 候选资格同时成立，计时从终止主节点前开始，包含选主、代理探测、重新建立客户端连接、写入提交及回读。通过主库代理确认之前提交的记录和新记录后停止计时。探针只重放带固定主键的幂等测试行。旧主重新加入后的数据追平另作校验。

默认租约 20 秒。使用 `DRILL_LOOPBACK=0 bash deploy/ha/drill` 比较独立容器 DNS 拓扑。可在临时环境指定 DRILL_TTL=15。DRILL_TTL=12 同时调整轮询和重试预算，只适合比较。不同网络拓扑和采样方式的结果应分开记录。脚本不会修改工作区的选主参数，无法代替多故障域和实际业务连接池演练。

使用 `bash deploy/state/isolated-cache-drill` 创建无外部网络的 Redis 双实例与三个 Sentinel，验证原有客户端重新发现、读取原值和写入新值。
