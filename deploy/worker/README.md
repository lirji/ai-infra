# 批处理工作节点

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

首批迁移对象为无状态执行节点。原有 PostgreSQL 租约和网关准入继续生效。每个 Pod 以 UID 注册，接收独立工作凭据，不下发 OpenAI 密钥。容器仅在收到协调器的有效心跳响应后就绪，退出时等待已有任务。PDB 限制主动中断，调度器优先跨主机分布。

## 接入前提

- 使用集群可访问、可信证书签发的内部 HTTPS 协调器。仅代理 /internal/batch/ 到入口，限制网络来源。不要向集群开放管理接口或使用本地 19220 端口，该端口拒绝内部请求。
- 目标命名空间预置 nexus-worker Secret 的 token 字段，与网关的工作令牌一致。使用集群能拉取的网关镜像，发布时指定不可变镜像摘要。
- 首次切换先确认没有待领取批次和运行中的租约。控制总执行槽，每个节点最多 3 个。验证脚本检查两个网关的节点数一致，且与 Kubernetes 就绪 Pod 的 UID 集合匹配。

## 验证

```sh
bash tests/worker-chart.sh
helm template nexus deploy/worker --set coordinator=https://coordinator.internal |
  kubectl --context docker-desktop -n nexus-runtime apply --dry-run=server -f -
```

固定配置默认两个副本。启用 autoscaling.enabled 前需要安装 KEDA，并配置 autoscaling.prometheus 为专属 HTTPS 数据源。Prometheus 应只包含目标集群的 gateway 任务。共享队列按最大值去重，默认每个节点 3 个排队任务，上限 6 个节点。指标缺失应触发错误。缩容先稳定 180 秒，之后每分钟最多移除一个节点。

## 本机 KEDA

本机使用 [官方 Helm Chart](https://keda.sh/docs/2.21/deploy/)，固定 2.21.1 及 SHA-256。bash deploy/keda/install-local 只针对 docker-desktop，安装命名空间为 keda，监视 nexus-runtime，限制 Secret 访问并关闭自定义伸缩资源通配权限。此操作涉及集群级资源，普通 Docker 构建、更新不会执行。

python3 tests/keda_local.py 在 nexus-runtime 创建临时 pause Deployment 和 cron ScaledObject，检查副本 1 → 2 → 1 后删除临时资源。bash tests/worker-chart.sh --live 从渲染配置中提取 PromQL，向本机真实 Prometheus 验证队列和指标缺失两种情况。查询仅采用采集健康、样本不超过 30 秒的网关。

## 连接 Docker Desktop

在已启用 KEDA、可访问 Docker 私有地址且没有活动批次的本机备用实例，执行 bash deploy/worker/connect。脚本使用当前 Docker 网络地址签发内部证书，复用 Web 容器的 8081 监听端口，TLS 请求进入受限代理，原有明文 API 路由保持兼容。代理仅支持带工作令牌的五种批次操作，以及固定的队列指标查询。KEDA 与工作节点信任本机签发的证书。每个节点仅获取工作令牌，Kubernetes 内不保存 OpenAI 密钥。

先等待 Kubernetes 工作节点就绪、HPA 能读取真实指标，再停止原 Docker 工作节点。双网关确认心跳后移除旧容器。标记 .local/cluster-workers 会让 scripts/docker-openai 加载集群配置，防止重复创建本地节点。不要单独使用基础 Compose 文件启动全栈。Docker 私网地址变化、证书到期或工作令牌变化时重新运行连接脚本，并确认 Pod 重新加载最新配置。

当前采用 2 至 6 个副本，队列为零时保持 2 个。已验证实时心跳、指标链路和权限。未向备用环境提交付费批次，实际业务高峰扩容仍需单独验收。Docker 停止不会卸载 Kubernetes 资源。
