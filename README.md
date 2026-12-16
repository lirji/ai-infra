# Ai-Infra · NexusAI

[六阶段优化路线与性能目标](docs/UPGRADE_ROADMAP.md)
[本机 Docker 部署与验证](deploy/docker/README.md) · [运行验证、持续压测与外部验收](docs/OPERATIONS_CLOSURE.md)

[自定义角色、属性策略、企业登录与压测](docs/TENANCY.md) · [费用结算、质量门禁和服务端记忆](docs/OPERATING_LOOP.md)。

[五项升级验收与已知限制](docs/ASSURANCE.md) · [运营控制台与万题实测](docs/SCALE.md) · 分布式调度、真实评测、路由回放、会话摘要、成本和告警处置。

[路由放量条件与严格输出验收](docs/ROUTE_QUALITY.md) · 批次绑定、故障恢复、独立题和 PostgreSQL 参考答案。

[最新本机验收与接入准备](docs/RESILIENCE.md) · 隔离主备演练、5 个监控目标、18 条规则、开放题盲评与多轮窗口。

[四阶段升级与真实验收](docs/PLATFORM_V2.md) · 双网关入口 19120、共享批次、真实评测、路由、缓存与预算。旧版单节点说明以此为准。

[全项目优化方案与验收标准](docs/OPTIMIZATION.md) · [执行记录](CODEX_PROGRESS.md)

多租户推理平台与 Kubernetes 实验环境。研发工作区使用真实 OpenAI 模型。Java 管理项目、版本和账本，Go 负责推理、缓存与批处理，React 提供操作界面。

## 快速开始

需要 JDK 21、Maven、Go 1.27.5、Python 3、Node 24 和 Docker Compose。先在当前环境提供 OPENAI_API_KEY。推理和在线嵌入会产生实际费用。

```sh
scripts/nexus build
scripts/nexus openai
scripts/nexus status
```

打开 [NexusAI 控制台](http://127.0.0.1:19104/)，使用 admin 和本机 .local/env 中 ADMIN_PASSWORD 登录，在研发项目创建推理密钥。首次切换发布 GPT-4.1，可选择 GPT-4.1 mini。密钥不写入代码。真实模式不回退模拟服务。

- [OpenAI 运行、预算、验证与对账](docs/OPENAI.md)是当前工作区入口。
- [运行手册](docs/RUNBOOK.md)包含监控、进程、隔离实验和故障处置。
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

- [架构升级、技术候选与控制台需求清单](docs/EVOLUTION.md)
