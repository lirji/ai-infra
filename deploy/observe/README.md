# Docker 网关追踪

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

要求本机启用集群工作节点及其 nginx 配置挂载。安装后通过 Grafana Explore 选择 Nexus Traces。自定义端口仅使用共享网络命名空间内的回环地址。

```sh
bash deploy/observe/setup
scripts/docker-openai verify
# 会短暂停止本机采集器，仅在允许丢失部分遥测的演练窗口运行
bash deploy/observe/drill
```

网关关闭访问日志，不接收 UDP 日志，不部署 Loki。Grafana 移除 Nexus Logs 数据源和日志面板。首次从旧环境迁移时核对残留 Loki 容器和专用日志卷的项目、挂载及使用者，避免误删其他数据。不要对完整项目清卷。

Collector 将脱敏追踪发送到 Tempo 与 Jaeger，移除 span 事件。采集器异常时 nginx 可回退至 Jaeger。Tempo 保留 72 小时追踪，费用账本、备份和账号审计各自独立。运行 `python3 tests/observe_runtime.py` 前加载 `scripts/env.sh`，以无凭据的 401 探针核对两条链路和数据源。通过 Prometheus 的平台目标及状态指标定位采集异常。
