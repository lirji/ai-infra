# 架构设计 · 从单机到 GPU 集群

> 当前研发工作区使用 [OpenAI 真实模式](OPENAI.md)。下文涉及 mock、模拟副本和两次调用限制的步骤仅适用于独立测试环境或旧版冒烟。真实工作区使用 scripts/verify --live。

> V1 之后的运行方式见[多副本与集群指南](FLEET.md)，测试结果以[最新逐项验收](FLEET_RESULTS.md)为准。

> 本页描述目标架构。当前控制面为单模块业务实现，独立进程与目录以[运行手册](RUNBOOK.md)为准。

## 1 交付边界

平台面向三类人。管理员登记引擎和模型版本，配置租户访问范围并发布。应用开发者通过 API Key 调用稳定别名，无需感知副本地址。运维和性能工程师追踪请求、复现拥塞并比较调度策略。首期不做训练、Agent 编排、模型市场交易或实际扣费。

```mermaid
flowchart LR
  UI[React 控制台] --> AG[Java 管理网关]
  AG --> CP[Java 控制面]
  CP --> DB[(PostgreSQL)]
  G[Go 推理网关] -.拉取策略与回传用量.-> CP
  SDK[应用或 SDK] --> G
  G --> M[模拟引擎]
  G --> A[OpenAI 或百炼]
  G -.自托管阶段.-> V[vLLM]
  G -.V2.-> S[SGLang]
  CP -.V3 期望配置.-> K[Kubernetes API]
  O[Operator] <-->|协调资源和状态| K
  K -.编排.-> V
  P[Prometheus] -.采集.-> G
  P -.采集.-> CP
  P -.自托管采集.-> V
  D[Grafana] --> P
```

实线表示首版主要依赖，虚线包含后台通信、指标采集和远期扩展。首版在单台开发机运行管理组件和模拟引擎，外部模型通过服务端访问，V2 自托管实验再接入私网 GPU。管理网关只处理管理入口，推理流不经过它。

## 2 进程、模块和写入权

| 部署单元 | 首版职责 | 后续拆分条件 |
|---|---|---|
| nexus-admin-gateway | Spring Cloud Gateway WebFlux，管理入口认证、追踪和限流，禁止引入 Mapper | 多管理服务沿用同一入口 |
| nexus-platform | 一个 MVC 进程，iam、model、serving、resource、metering 按领域组织，独占业务库写权限 | 独立扩容、发布频率或故障域有实证时拆出用量、资源、评测等服务 |
| nexus-gateway | Go 负责协议、身份校验、模型路由、准入、流式代理、用量暂存与上报 | V2 多副本时引入共享配额协调，分配独立实例标识 |
| nexus-runtime | Python 模拟引擎、模型启动配置、实验与兼容性校验。网关直连供应商或引擎原生服务 | 引擎能力按适配器注册，性能实验扩大后独立 nexus-benchmark |
| nexus-console | React 控制台，管理操作经管理网关，推理调试使用受限凭证 | 单独构建和发布 |
| nexus-operator | V3 负责 Kubernetes 协调、工作负载和状态回写 | 有拓扑调度缺口时评估调度插件 |

前后端分仓，以上名称是规划。Java 管理网关与平台放在同一 Maven 多模块后端仓库，分开打包。每个业务域内部按 controller、application、domain、infrastructure 按需组织。公共模块只放稳定契约与技术能力。Go 按 auth、protocol、admission、router、balancer、proxy、metering、telemetry 分包。部署文件先随平台维护，跨仓联调稳定后提取 nexus-deploy。

## 3 一次发布和一次请求

1. 管理员登记模型版本、制品摘要和受信实例标识。首版登记供应商渠道与远程模型 ID，制品摘要只适用于自托管模型，模拟服务由 Compose 启动，平台负责接入、验证、发布与摘流。界面不接受任意运行命令或任意目标 URL。
2. 服务检查模型标识和就绪状态，托管渠道试推理仅在显式开启冒烟时执行。管理员发布时在短事务中保存路由版本、审计和期望变更，事务外生成可重放的完整快照。
3. 网关按版本拉取并校验快照，原子替换本地引用。界面区分已保存与已生效。请求固定使用进入时的策略版本，另行检查实例可用性。旧实例先摘流再停机。
4. 客户端请求经过鉴权、租户范围校验、并发准入和副本选择。网关写入本地请求记录后发往引擎，增量转发，取消时向上游传播。终态用量由后台幂等上报。详细语义见[契约](CONTRACTS.md)。
5. 管理面暂时不可用时，推理仅在快照有效且本地记录可持久化的窗口继续。单网关和单一上游 均是首版单点，暂不承诺高可用。

## 4 调度的三个层次

| 层次 | 选择对象 | 核心约束 |
|---|---|---|
| 请求分配 | Go 网关从同一授权版本选择副本 | 先过滤未就绪、排空、租户不匹配和容量不足实例，再比较负载 |
| 引擎调度 | vLLM 等决定下一批执行的序列 | 批处理、KV Cache、Prefill 和 Decode，由引擎管理 |
| 集群调度 | Kubernetes 为 Pod 选择节点和设备 | GPU 数量、显存规格、拓扑、租户资源配额和节点健康 |

V1 单渠道建立直连基线，外部 API 只观察请求侧信号，不推测云端 GPU、队列或 KV 状态。V2 在同一工作负载上依次比较轮询、加权轮询、最少在途、最短队列和 Token 感知策略。V4 再尝试前缀亲和与 KV 感知。可比较预计排队、预填充、生成与传输时间之和，先校准各项预测误差。缺乏可信缓存信号时退回最少在途，禁止把前缀相似度当实际命中率。

例如 A、B、C 分别有 20、3、8 个等待请求，KV 占用 92%、45%、65%。短请求可先试 B。长请求只有在 C 可复用前缀带来的收益超过额外等待时才选 C。这是实验假设。

## 5 集群演进

V3 将发布意图投影到自定义资源。参考 [Kubernetes 控制器模型](https://kubernetes.io/docs/concepts/architecture/controller/)，平台只写 spec，Operator 写 status 并协调子资源。以下为设计样例，尚无 CRD 可应用。

```yaml
apiVersion: infra.nexus.ai/v1alpha1
kind: InferenceService
metadata:
  name: demo-chat
spec:
  revision: r1
  modelVersion: demo-v1
  runtime:
    engine: vllm
    tensorParallelSize: 1
    maxModelLen: 8192
  gpuPerReplica: 1
  autoscaling:
    minReplicas: 2
    maxReplicas: 8
    targetWaitingRequests: 10
```

以资源 UID、generation 和副本标识协调，拒收旧代状态。扩缩容由单一控制器决定副本数，综合排队、TTFT、启动耗时和预算，设冷却期与上下限。发布失败保留旧代，删除等待摘流与资源释放。具体容量待硬件验证。

## 6 产品导航

| 区域 | 首版 | 后续 |
|---|---|---|
| 工作台与可观测性 | 请求量、失败、首字延迟和追踪入口 | 节点、GPU、告警与成本归因 |
| 模型中心与推理服务 | 模型版本、接入实例、发布、调试、摘流 | 制品托管、灰度、回滚、自动伸缩 |
| AI 网关与系统管理 | 密钥、授权、基础并发、审计 | 规则编辑、租户自助、细粒度配额 |
| 性能实验室 | 脚本生成对照报告 | 页面发起任务、引擎与量化对比 |
| 算力与成本中心 | 只读实例状态与用量 | 资源池、GPU 分配、价格版本、账单和对账 |

后续方向包括 TensorRT-LLM、分布式 KV Cache、PD 分离和多 GPU 并行。引入条件见[实施计划](IMPLEMENTATION_PLAN.md)。
