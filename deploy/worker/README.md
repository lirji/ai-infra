# 批处理工作节点

首批迁移对象为无状态执行节点。原有 PostgreSQL 租约和网关准入继续生效。每个 Pod 以 UID 注册，接收独立工作凭据，不下发 OpenAI 密钥。容器仅在收到协调器的有效心跳响应后就绪，退出时等待已有任务。PDB 限制主动中断，调度器优先跨主机分布。

## 接入前提

- 使用集群可访问、可信证书签发的内部 HTTPS 协调器。仅代理 /internal/batch/ 到入口，限制网络来源。不要向集群开放管理接口或使用本地 19220 端口，该端口拒绝内部请求。
- 目标命名空间预置 nexus-worker Secret 的 token 字段，与网关的工作令牌一致。使用集群能拉取的网关镜像，发布时指定不可变镜像摘要。
- 首次切换先确认没有待领取批次和运行中的租约。控制总执行槽，每个节点最多 3 个。Docker 验证脚本以两个节点为基准，不能同时拿它校验弹性副本数。

## 验证

```sh
bash tests/worker-chart.sh
helm template nexus deploy/worker --set coordinator=https://coordinator.internal |
  kubectl --context docker-desktop apply --dry-run=server -f -
```

固定配置默认两个副本。启用 autoscaling.enabled 前需要安装 KEDA，并配置 autoscaling.prometheus 为专属 HTTPS 数据源。Prometheus 应只包含目标集群的 gateway 任务。共享队列按最大值去重，默认每个节点 3 个排队任务，上限 6 个节点。指标缺失应触发错误。缩容先稳定 180 秒，之后每分钟最多移除一个节点。

当前只验证 Helm 渲染、拒绝错误配置和本地服务端试运行。扩缩容、证书、镜像拉取、跨节点容灾需在具备上述条件后验证。
