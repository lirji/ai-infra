# Ai-Infra · NexusAI

面向多租户推理的单机开发版。Java 管理面维护项目、密钥和模型版本，Go 网关负责准入、SSE、取消及用量恢复，React 提供操作界面，Python 模拟引擎用于可重复测试。默认使用本地模型模拟服务，不调用收费接口。

## 快速开始

需要 JDK 21、Maven、Go 1.27.5、Python 3、Node 24 和 Docker Compose。详见[运行手册](docs/RUNBOOK.md)。

```sh
scripts/nexus build
scripts/nexus up
```

打开 [NexusAI 控制台](http://127.0.0.1:19104/)，本地账号 admin，密码取自首次初始化生成的 .local/env 中 ADMIN_PASSWORD。先创建项目密钥，再进入在线调试。输入 !slow 可以测试取消。

[实测记录](docs/RESULTS.md)包含通过项、故障恢复和短测数据。OpenAI 流式冒烟已通过，普通请求和百炼实测、监控仪表盘仍待完整验收。未部署生产。

## 源码

| 目录 | 职责 |
|---|---|
| control、edge | Java 控制面、PostgreSQL 迁移和管理网关 |
| gateway、runtime | Go 网关与 Python 模拟引擎 |
| nexus-console | 可独立构建的前端源码，无需额外克隆或初始化子模块 |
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
