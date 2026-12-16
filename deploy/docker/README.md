# 本机 Docker · OpenAI

这是已有 NexusAI 工作区的独立副本。全部端口仅绑定宿主机回环地址。使用原工作区的管理员登录信息。

| 服务 | 入口 |
|---|---|
| 控制台 | http://127.0.0.1:19204/ |
| OpenAI 兼容 API | http://127.0.0.1:19220/v1 |
| 网关就绪数 | http://127.0.0.1:19220/ready |
| Prometheus | http://127.0.0.1:19205/ |
| Grafana | http://127.0.0.1:19206/d/nexus |
| Jaeger | http://127.0.0.1:19215/ |

## 首次部署与更新

在仓库根目录执行。需要 Docker Compose v2、Java 21、Maven、Go、Node.js、Python 3 和本机 Chrome。沿用已有的 .local/env、.local/openai-profile 和环境变量 OPENAI_API_KEY。默认网段 10.219.95.0/28 如有冲突，在首次启动前设置 NEXUS_POD_SUBNET。

```sh
scripts/docker-openai build
# 仅首次创建空副本时执行下一行。源库需在线，复制期间暂停业务写入。
scripts/docker-openai seed
scripts/docker-openai up
scripts/docker-openai status
scripts/docker-openai verify
```

更新时跳过 seed。seed 按顺序复制主库和向量库，两个库分别恢复到独立卷，无法保证跨库同一时点一致。源库有有效调用密钥、排队或运行中评测、未完成批次，或目标库已有表时会拒绝初始化。两套环境后续的账单、配额、密钥与配置独立。仅在一套环境中开启真实流量，避免同一 OpenAI 账户的预算被重复使用。

verify 在指标采集完成后执行，检查双网关、工作节点、权限、监控和浏览器页面，不提交推理。首次启动或更新后，监控可能需要几个采集周期才有数据。实际生成、嵌入和质量评测会消耗 OpenAI 用量。

## 停止与恢复

scripts/docker-openai stop 保留数据。OpenAI 密钥经标准输入写入内存卷，Docker 重启或全部容器停止后，应在已加载密钥的终端重新执行 scripts/docker-openai up。更换密钥时先 stop 再 up，使两个网关重新读取。其他服务设置位于本机私有目录 .local/docker-secrets，随数据卷一起保护。不要提交本机设置或数据库快照。

该部署共享单机网络命名空间。两个网关仅提供进程级冗余。不要把端口直接对公网开放。原生实例的长测与 Docker 实例分开统计。

## 后续优化与验收

1. 先增加网关等待密钥的告警、工作节点各自心跳检查及跨实例预算保护。用冷启动和单节点中断演练验证，确保告警能指出具体故障。
2. 将工作区每 4 秒全量刷新拆成轻量版本检查和按需查询。追踪每分钟查询量、返回字节数与变更可见延迟。
3. 控制台按路由拆包，对比首次加载的脚本体积、解析时间和首屏渲染时间。
4. 核对 decision_log 的 decision_project_time、decision_by_time 及 usage_record 的 usage_by_time、usage_by_project。两组索引定义分别相同，先在副本检查约束依赖、查询计划和写入吞吐，再用独立迁移去重。
5. 在独立副本对当前版本执行持续稳定性、过载恢复与跨主机故障演练，分开记录本地控制请求和真实 OpenAI 推理结果。
