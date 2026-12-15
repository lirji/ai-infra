# Ai-Infra · NexusAI

[全项目优化方案与验收标准](docs/OPTIMIZATION.md) · [执行记录](CODEX_PROGRESS.md)
多租户推理平台与 Kubernetes 实验环境。Java 管理面维护项目、密钥和模型版本，Go 网关负责准入、SSE、取消及用量恢复，React 提供操作界面，Python 模拟引擎用于可重复测试。默认使用本地模型模拟服务，不调用收费接口。

## 快速开始

需要 JDK 21、Maven、Go 1.27.5、Python 3、Node 24 和 Docker Compose。详见[运行手册](docs/RUNBOOK.md)。

```sh
scripts/nexus build
scripts/nexus up
```

打开 [NexusAI 控制台](http://127.0.0.1:19104/)，本地账号 admin，密码取自首次初始化生成的 .local/env 中 ADMIN_PASSWORD。先创建项目密钥，再进入在线调试。输入 !slow 可以测试取消。

真实模型联调使用 OpenAI 的 `gpt-4.1-mini`。在环境中设置 OPENAI_API_KEY 后，执行 `scripts/nexus openai-probe` 将消耗额度，最多调用两次。命令独立运行，不改变控制台当前绑定。详见[验证记录](docs/FLEET_RESULTS.md#openai-联调)。

进入流量管理调整三个模拟副本、共享配额和 OpenAI 日预算。请求记录可按链路编号定位耗时。性能实验可对比加权轮询、最少在途、前缀亲和和延迟自适应。算力中心展示本地 Kubernetes 观测。默认启动不改动 Kubernetes。

- [向量缓存、独立试卷和工作节点](docs/ADVANCED.md)说明 OpenAI 嵌入、pgvector 阈值校准、双模型成本对照和租约接管。
- [语义缓存、智能路由与异步推理](docs/INFERENCE.md)说明在线调试、费用口径、批任务 API 与恢复限制。
- [服务目标、成本分析与评测](docs/OPERATIONS.md)说明 Jaeger 追踪、全局告警、费用核对和两套数据集。
- [模型灰度与回退](docs/ROLLOUTS.md)涵盖 OpenAI 双模型分流、失败阈值、兼容行为和自动验收。
- [网关治理指南](docs/GOVERNANCE.md)说明日预算、熔断、请求关联与故障演练。
- [多副本、集群与硬件指南](docs/FLEET.md)说明实验操作与恢复方法。
- [最新验收与测量](docs/FLEET_RESULTS.md)涵盖 OpenAI、双网关竞争、Kubernetes 伸缩、监控和 Metal 算子。NVIDIA 多卡仍待授权环境验证。
- [V1 历史验收](docs/RESULTS.md)保留先前测试边界。未部署生产。

## 源码

| 目录 | 职责 |
|---|---|
| control、edge | Java 控制面、PostgreSQL 迁移和管理网关 |
| gateway、runtime | Go 网关与 Python 模拟引擎 |
| nexus-console | 可独立构建的前端源码，无需额外克隆或初始化子模块 |
| cluster | 本地 CRD、协调器、故障演练和 GPU 计划生成 |
| tests、scripts、monitor | 本机验证、构建与监控配置 |

## 阅读顺序

| 想解决的问题 | 权威文档 |
|---|---|
| 为什么分三个面，最终有哪些服务和页面 | [架构设计](docs/ARCHITECTURE.md) |
| 本机能运行什么，哪些技术要锁版本 | [技术选型与环境](docs/TECH_SELECTION.md) |
| 每个版本做什么，先后顺序与工作量 | [实施计划](docs/IMPLEMENTATION_PLAN.md) |
| 接口、数据归属、状态与失败语义 | [接口与数据契约](docs/CONTRACTS.md) |
| 方案有哪些缺口，何时允许进入下一步 | [技术评审](docs/TECH_REVIEW.md) |
| 怎么验收、压测与回退 | [验证与发布](docs/VERIFICATION.md) |
| 接续工作从哪里开始 | [唯一进度记录](CODEX_PROGRESS.md) |


[OpenAPI 文本推理子集](docs/openapi.yaml) · [本地运行手册](docs/RUNBOOK.md) · [验证结果](docs/RESULTS.md)
