# 本机主库与缓存高可用

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

仅用于 Docker Desktop 的 nexus-openai 备用工作区。运行时使用 scripts/docker-openai，禁止绕过 .local/state-ha 直接用基础 Compose 文件全量启动。原 nexus-openai_database 卷保持离线。启用后 db 为 HAProxy，所有原有客户端继续访问 19432。主库使用两台 PostgreSQL 16、Patroni 和三成员 etcd。三台 Sentinel 以两票为仲裁阈值，网关发现两台 Redis 中的主节点。

所有监听端口都限于同一网络命名空间的回环。该空间内的进程互信，客户端沿用 nexus 用户的本机免密访问，复制和管理员使用独立凭据。宿主机、共享网络入口、代理与向量库仍有单点风险。该配置提供单机进程级接管。Redis 只承载缓存及短期合并请求标记，不能替代数据库幂等账本。

## 主库探测与资源竞争

HAProxy 只接受 Patroni 的 /primary 返回 200。稳定时每秒检查，单次检查响应超时 3 秒，状态变化期间以 500 毫秒间隔复查。连续两次失败仍会摘除节点并断开旧连接，两次成功才恢复。相比原先 2 秒超时，这会延长完全无响应时的检测窗口。切主安全依赖 Patroni 仲裁，不能以 TCP 端口代替角色验证。

Docker Desktop 竞争 CPU 时，PgBouncer 使用 3072 相对权重，Grafana、Jaeger、Loki 和 Tempo 各 768，主库与代理各 4096。权重不保证固定核心数量。变更后执行 `python3 tests/state_runtime.py` 和 `scripts/docker-openai verify`，分别核对主备、归档、监控与日志链路。控制面重启期间策略刷新仍可能暂停，需同时核对网关就绪和长测记录。

## 新环境切换

要求原 Docker 副本空闲，已迁移集群工作节点，当前无有效调用密钥、评测及批次，原生实例持有付费权。先构建当前网关镜像和基础服务，再执行以下步骤。不要在已切换的实例重做。

```sh
bash deploy/state/build
python3 deploy/state/config.py
docker compose -f deploy/docker/compose.yaml -f .local/docker-secrets/services.json up --no-deps -d dcs1 dcs2 dcs3 pg1 cache1 cache2 sentinel1 sentinel2 sentinel3
# 等待 pg1 初始化成功并持有主库锁
docker compose -f deploy/docker/compose.yaml -f .local/docker-secrets/services.json up --no-deps -d pg2
bash deploy/state/drill
bash deploy/state/cache-drill
bash deploy/state/cutover
bash deploy/state/cutover activate
bash deploy/docker/roll-gateways
scripts/docker-openai verify
```

切换前先使用独立试验库验证还原。正式复制期间暂停备用实例写入进程，以事务恢复新库，逐表比对行数、内容摘要及序列值。双重校验通过后写入 .local/state-ha，恢复服务。确认两个网关使用 Sentinel 且原单节点 Redis 无客户端和数据后再移除旧缓存容器。

## 故障恢复

切换失败且尚未开放新库写入时，脚本尝试恢复旧入口。发生宿主机中断时先核实容器是否仍暂停、是否写入标记和实际主库地址。不要删除任何数据库卷。已开放写入后旧卷仅为切换时点快照，禁止直接回指，须先完整同步新数据并对账。配置缺失时从备份恢复 .local/docker-secrets、.local/state-ha 与配套卷，不要重新生成密码。

Patroni 与数据库均确认同步才允许演练。同步模式允许备机离线时继续单节点写入，该期间无法保证再次故障后无损恢复。日常检查 python3 tests/state_runtime.py，确认仲裁、角色、复制状态与代理指向。演练脚本仅供首次迁移前使用。
