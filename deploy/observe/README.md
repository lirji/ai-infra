# Docker 网关访问日志和追踪

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

要求本机启用集群工作节点及其 nginx 配置挂载。安装后通过 Grafana Explore 选择 Nexus Logs 或 Nexus Traces。自定义端口仅使用共享网络命名空间内的回环地址。

```sh
bash deploy/observe/setup
scripts/docker-openai verify
# 会短暂停止本机采集器，仅在允许丢失部分遥测的演练窗口运行
bash deploy/observe/drill
```

在 Nexus Logs 执行 `{service_name="nexus-gateway"} |= "status=401"`，展开日志后使用 TraceID 查看 Tempo。在 Tempo 的 span 中可按相同追踪编号查询前后两分钟的入口日志。只有经 Web 的 /v1/ 请求且响应带两个有效编号才有对应访问记录。时间、状态和请求编号不作为索引标签。不会采集请求体、查询字符串或认证头作为访问日志。

- Collector 将 OTLP 追踪送往 Tempo 与 Jaeger。仅保留指定 span 属性，删除 span 事件。采集器连接失败时，nginx 可直接回退至原有 Jaeger 导出路径，该路径沿用原始采样与属性。按批次重新选择上游，避免连接长期停留在回退端。
- 访问日志使用本地 UDP，采集器停机或拥塞时可丢失，恢复后首个数据报也可能丢失。演练分别核对回退、恢复后的首条 Tempo 追踪和随后一条完整关联记录。禁止用此通道对账。Loki 与 Tempo 的本机保留配置为 72 小时，实际删除取决于后台压缩进度。
- 采集失败时查看 platform 各目标健康和 collector 日志。手动回退可移走 .local/worker-tls/ 下的 trace.route、trace.stream、trace.access 三个文件，执行 nginx -t 成功后再 nginx -s reload。保留原来的 TLS 文件和 private.conf。首次从旧 TCP 转发升级时，需要在维护窗口重启 web 释放老连接。
