# NexusAI 文档索引

**企业 AI 平台拓展（20 项）** · [完成度复核与后续开发计划](ai-expansion/delivery/README.md) · [75 条开发任务 CSV](ai-expansion/delivery/BACKLOG.csv) · [五个可复现反例](ai-expansion/delivery/REGRESSION.md) · [42 项系统风险](ai-expansion/delivery/README.md#risks) · [容量、联合验收与回退](ai-expansion/delivery/OPERATIONS.md)

当前与历史依据　[可运行入口和验收缺口](ai-expansion/OPERATIONS.md) · [首版设计与依赖](ai-expansion/IMPLEMENTATION.md) · [验收用例](ai-expansion/ACCEPTANCE.md) · [离线对照实验](ai-expansion/REPRO.md)

按模块查看详细设计　[任务追踪与效益](ai-expansion/CORE.md) · [知识、评测与变更影响](ai-expansion/QUALITY.md) · [SDK、技能、记忆与 Agent](ai-expansion/APPLICATIONS.md) · [上下文、模型与算力](ai-expansion/INFERENCE.md)

[全项目迭代报告（2026-12-29 提案）](iteration-2026-12/REPORT.md) · [实施方案与排期](iteration-2026-12/IMPLEMENTATION.md) · [详细设计与验收矩阵](iteration-2026-12/DESIGN.md) · [可复现实验](iteration-2026-12/REPRO.md)

**六项剩余工作** · [实施顺序与外部输入](iteration-2026-12/IMPLEMENTATION.md#next) · [工程设计和验收用例](iteration-2026-12/DESIGN.md#next-design) · [隔离复验](iteration-2026-12/REPRO.md#next-checks)

[企业 AI 应用联动方案与详细设计](AI_APPLICATION_INTEGRATION.md)

[English home](../README.md) · [中文首页](../README_CN.md) · [首次运行](../README_CN.md#快速开始) · [API 速查（用浏览器打开本地 HTML）](API.html) · [API 定义](openapi.yaml)

**English guides** · [API contracts](CONTRACTS_EN.md) · [Local runbook](RUNBOOK_EN.md) · [Docker deployment](../deploy/docker/README_EN.md)

## 选择运行环境

| 环境 | 入口 | 使用边界 |
| --- | --- | --- |
| [临时沙箱](../scripts/sandbox.py) | 启动时打印的随机端口 | 仅模拟对话，不连接已有工作区 |
| [本机测试环境](../README_CN.md#启动本机测试环境) | 控制台 19104，推理 19102 | 独立测试机使用模拟模型。普通 `up` 会选择真实模式 |
| [本机 OpenAI](OPENAI.md) | 控制台 19104，推理 19120 | 双网关，推理和嵌入可能计费 |
| [Docker 副本](../deploy/docker/README.md) | 控制台 19204，推理 19220 | 从已有工作区初始化，切换前先核对预算归属 |

## 按任务查阅

[企业 Agent 技能](AGENT_SKILLS.md)

| 任务 | 指南 |
| --- | --- |
| 接续切片 v9 第十七批 | [实施与联验](results/chunking-v9-integration.md) · [实施方案](chunking-v9/ACCEPTANCE_PLAN.md) · [详细设计与用例](chunking-v9/ACCEPTANCE_DESIGN.md) · [第十六批 R0–R8 实施与复验](results/chunking-v9-readiness.md) · [R0–R8 总体方案](chunking-v9/READINESS_PLAN.md) · [原验收矩阵](chunking-v9/READINESS_DESIGN.md#验收矩阵) · [真实资源验收](chunking-v9/IMPLEMENTATION.md#v9-18-真实资源验收) |
| 实施知识库切片 v9 | [技术设计](CHUNKING_V9.md) · [首批复验](results/chunking-v9.md) · [逐句证据联验](results/chunking-v9-evidence.md) · [表格复验](results/chunking-v9-tables.md) · [跨页复验](results/chunking-v9-boundaries.md) · [PDF 网格](results/chunking-v9-grids.md) · [合并格与多段引用](results/chunking-v9-spans.md) · [模板审批与任务绑定](results/chunking-v9-templates.md) · [逐句回执与严格摘录](results/chunking-v9-stream.md) · [受管入库与迁移联验](results/chunking-v9-runtime.md) · [自动路由与盘点](results/chunking-v9-routing.md) · [G0 候选登记](results/chunking-v9-bootstrap.md) · [后台重建与追平](results/chunking-v9-rebuild.md) · [影子对照](results/chunking-v9-shadow.md) · [首次接管与回切](results/chunking-v9-rollback.md) · [物理往返与冷恢复](results/chunking-v9-physical.md) · [身份复验](results/chunking-v9-physical.md#身份与重放复验) · [分步实施清单](chunking-v9/IMPLEMENTATION.md) · [迁移与回滚演练](chunking-v9/MIGRATION.md) |
| 复查切片基线 | [Chunking 重构方案](CHUNKING_REFACTOR.md) · [v8 离线结果](results/chunking-v8.md) · [问题与验收清单](CHUNKING_AUDIT.md) · [Java 离线复验](results/chunking-15a6068.md) |
| 理解请求、授权与失败语义 | [接口和数据契约](CONTRACTS.md) · [租户与权限](TENANCY.md) · [供应商接入](PROVIDERS.md) |
| 调试生成和批处理 | [缓存、路由与异步推理](INFERENCE.md) · [向量匹配与任务接管](ADVANCED.md) |
| 控制发布风险 | [模型灰度与回退](ROLLOUTS.md) · [预算与熔断](GOVERNANCE.md) · [路由质量门槛](ROUTE_QUALITY.md) |
| 评估成本与质量 | [账单、门禁与记忆](OPERATING_LOOP.md) · [评测与路由回放](SCALE.md) · [服务目标与追踪](OPERATIONS.md) |
| 排查运行问题 | [本机运行手册](RUNBOOK.md) · [运行验证和长测](OPERATIONS_CLOSURE.md) · [多副本与集群实验](FLEET.md) |

## 部署与恢复

以下指南针对不同实验环境。请先核对各自前提，故障演练可能中断服务。

- **数据与凭据** · [主库与缓存](../deploy/state/README.md) · [主库故障演练](../deploy/ha/README.md) · [物理备份与恢复](../deploy/recovery/README.md) · [Vault](../deploy/vault/README.md)
- **运行与观测** · [批处理节点](../deploy/worker/README.md) · [日志和追踪](../deploy/observe/README.md)
- **事件投递** · [运营事件通道](../deploy/bus/README.md) · [JetStream 三副本](../deploy/quorum/README.md)

## 设计与验证记录

设计文档包含候选方案。运行参数以[启动脚本](../scripts/nexus)和对应环境的指南为准。测试结果仅适用于记录中的版本、数据集和硬件。

- [架构设计](ARCHITECTURE.md) · [技术选型](TECH_SELECTION.md) · [技术评审](TECH_REVIEW.md) · [验证与发布](VERIFICATION.md)
- [双网关与共享批次](PLATFORM_V2.md) · [已知限制](ASSURANCE.md) · [恢复测试](RESILIENCE.md) · [集群与硬件结果](FLEET_RESULTS.md) · [早期单机结果](RESULTS.md)
- [实施计划](IMPLEMENTATION_PLAN.md) · [架构演进](EVOLUTION.md) · [架构升级](ARCHITECTURE_UPGRADE.md) · [容量与稳定性](SCALE_HARDENING.md) · [发布后审查](POST_RELEASE_REVIEW.md) · [优化方案](OPTIMIZATION.md) · [路线与目标](UPGRADE_ROADMAP.md)
