# 多副本推理、集群与实验操作指南

> 当前研发工作区使用 [OpenAI 真实模式](OPENAI.md)。下文涉及 mock、模拟副本和两次调用限制的步骤仅适用于独立测试环境或旧版冒烟。真实工作区使用 scripts/verify --live。

## 本地运行

先按[启动手册](RUNBOOK.md)构建和启动。三台本地模拟引擎分别监听 19103、19107、19108。主网关监听 19102，双进程测试临时使用 19109。模拟副本池和 Kubernetes 演练服务是两套独立运行环境，线上路由没有自动切入集群。

1. 登录控制台，进入流量管理。admin 可以修改规则，team 仅能查看本项目规则。探针和调度计数反映主网关全局物理副本，项目用量独立统计。
2. 调整权重为 1、2、0，等网关同步。普通轮询下第三台排空，其余两台承接新流量。至少保留一台正权重副本。恢复为 1、1、1 后可以试最少在途或前缀亲和。
3. 在性能实验页运行对比。每次对四个策略分别执行 12 个非流式请求，固定并发 3。新数据集包含第三副本 40 ms 人工延迟，见[网关治理](GOVERNANCE.md)。实验使用独立路由状态，同一进程同时允许一个实验，记录保留在 PostgreSQL。统计不进入租户用量表。表格展开查看每个副本和原始延迟，最近 12 次实验可切换。
4. 启动监控用 `scripts/nexus metrics`，会检查三个 Prometheus 目标和二十条 Grafana 查询。浏览器打开 [Grafana](http://127.0.0.1:19106/d/nexus)，账号 admin，密码来自 .local/env 的 GRAFANA_PASSWORD。停止监控用 `scripts/nexus metrics-stop`。

## 配额和失败语义

共享配额初始关闭。启用后，项目每分钟请求数、令牌预算和并发在 PostgreSQL 上按项目加行锁。每次授予使用唯一请求编号，读取过去 60 秒内的预留。模拟请求按 8 个输入 Token 加最大输出预留，其他渠道用消息字节和开销估计，不能作为财务上限。控制面不可用或协调超时则拒绝新请求。状态未知的请求仍可能留有预留。

用量入库与释放名额同事务。已知消耗按实结算，缺失用量保留原预算到分钟窗口结束，40 秒后释放悬挂并发。待核对量包含已关闭但无计数、超出租约的记录。切换开关以网关加载新配置为准，旧快照过期窗口为 15 秒。两网关演练会逐一等待策略到达，控制台 ACK 仍为单网关视角。

网关本地同时执行上限 8，额外等待队列上限 16，最长等 120 ms。调度器优先把下个名额给不同项目，在当前双项目下轮流执行。超过两个项目需要扩展为完整加权公平队列。前缀亲和仅使用项目、模型、角色和前 128 字节的摘要，时效 60 秒，最多 1024 项。实例无效或有更空闲实例时放弃亲和。这只是一种路由提示，不能证明真实 KV 命中。

| 接口 | 行为 |
|---|---|
| GET /admin/v1/projects/{p}/fleet | 返回规则、节点、最近实验，管理员额外可见本机集群及 Metal 实验快照 |
| POST /admin/v1/projects/{p}/fleet | 管理员按 generation 条件更新 strategy、a/b/c、strict、rpm、tpm、parallel、daily_usd；并发冲突 409 |
| POST /admin/v1/projects/{p}/lab | 固定模拟负载，成功返回实验 ID，原始样本随项目保存 |
| POST /internal/v1/reserve | 内部服务按请求号、项目、预算和规则版本申请，达到限制返回 429 |

## 集群演练

脚本只面向本机 docker-desktop，固定命名空间 nexus-lab。需要 kubectl 和可用的 Docker Desktop Kubernetes。引擎使用固定摘要的 arm64 容器中已有的 Python 解释器，通过只读 ConfigMap 加载 runtime/mock.py。未申请额外 RBAC。开发机控制器继承当前 kubectl 用户权限，正式部署前需收敛到命名空间最小权限。

```sh
scripts/nexus cluster
kubectl --context docker-desktop -n nexus-lab patch inferenceservices.infra.nexus.ai nexus-chat --type=merge -p '{"spec":{"owner":"operator"}}'
scripts/nexus watch
kubectl --context docker-desktop -n nexus-lab get pods,svc,deployment
```

首次初始化默认 observe，不覆盖已有同名业务对象。operator 模式按资源 UID、generation、resourceVersion 和模型摘要协调，预热完成需同时确认新版 Pod 已就绪。拉取不到活动指标时避免缩容，最大 3 个副本，缩容冷却 45 秒，终止前留 32 秒排空。ClusterIP 只供本地演练。集群快照过期超过 30 秒时控制台明确提示。

`scripts/nexus drill` 会暂停后台协调器，使用本机 19110 临时转发进行故障演练，并在结束时恢复原服务意图。结束后执行 `scripts/nexus watch` 恢复连续协调。`scripts/nexus unwatch` 仅停止该后台进程。要释放实验资源，先 unwatch，逐项确认仅有本任务资源，再删除 nexus-chat 自定义资源，由 ownerReferences 回收子资源。不要删除共用集群或直接删除整个命名空间。主栈、监控和 Kubernetes 分开启停。

## 模型及硬件

| 模式 | 上游 | 约束 |
|---|---|---|
| `scripts/nexus manual ollama` | 本机 19111，qwen3:8b | 需已有 Ollama 引擎。可先执行 `OLLAMA_HOST=127.0.0.1:19111 OLLAMA_NO_CLOUD=1 ollama serve` |
| `scripts/nexus manual vllm` | 本机 19112，nexus-chat | 先启动受控引擎或本地转发 |
| `scripts/nexus manual sglang` | 本机 19113，nexus-chat | 同上，单独验证版本参数 |

仅研发工作区可发布自托管渠道。切换模式需要执行对应 manual 命令，进入模型发布页登记表中模型 ID，再发布。调试后先恢复 mock-chat，再执行 restart。tests/local_model.py 是专用离线验收，在 manual ollama 模式下使用空闲端口 19111 和已有权重，测试完成自动停止测试进程、撤销凭证和恢复绑定。

```sh
python3 runtime/gpu_lab.py plan vllm --model /models/checkpoint --tp 2
python3 runtime/gpu_lab.py plan sglang --model /models/checkpoint --tp 2
python3 runtime/gpu_lab.py measure mock
python3 cluster/test_plan.py
python3 runtime/metal_lab.py --samples 40
```

Metal 实验在同一块本机 GPU 上使用固定合成输入。每组预热 3 次，`--samples` 可选 12 到 100 次，默认 12。增加 `--no-save` 可仅打印本轮统计。默认在所有测量成功后原子替换 `.local/metal.json`，供原生管理员查看。报告含每组原始耗时、中位数和 P95，以及交替执行两种注意力实现的逐对耗时比中位数与融合更快次数。报告超过控制面读取上限或含无效数值时不会覆盖原报告。

plan 仅打印启动命令。切换到 serve 需真实 NVIDIA 测试机、已安装的对应引擎和本地模型；measure 的真实模式也需设备与权重，报告中显式填入精度、引擎版本和并行度。脚本校验权重目录摘要，分别保存原始 TTFT、总延迟、输出量和固定算术题准确率。模拟结果不允许通过质量门槛。实际比较前核实引擎使用的确为同一份权重，确认设备拓扑与预算，不能仅凭同一别名推断等价。

cluster/gpu_plan.py 只生成 Deployment 和 Service 清单，要求固定镜像摘要、模型摘要、只读 PVC、节点池、命名空间和 GPU 预算，额外预留一个滚动副本。生成的摘要是标注，不代替运行前校验。当前本机协调器只管理 mock，GPU 的部署清单需在目标环境另行验证。

参考 [vLLM 启动参数](https://docs.vllm.ai/en/stable/cli/serve/)、[SGLang 启动示例](https://docs.sglang.io/cookbook/autoregressive/Llama/Llama3.3-70B) 和 [vLLM 分离预填充](https://docs.vllm.ai/en/latest/features/disagg_prefill/)。PD 模式仅对已有 19114 代理测量，不自动配置跨机 KV 传输。Metal 实验要求安装 MLX，本机为 0.31.2，单设备跨进程实验不能代替独立 GPU 的 PD 测试。

## 回归入口

- `scripts/nexus fleet` 在验证项目中切换规则、停启第三副本并争抢共享配额。需默认模拟配置和空闲的 19109。请勿与其他测试并行。
- `scripts/nexus check` 与 `scripts/nexus recovery` 回归原始协议、浏览器流程和恢复。
- `source scripts/env.sh && (cd nexus-console && node fleet-test.mjs)` 验证新增页面。需要本地 Chrome、集群快照、管理员权限及研发项目默认轮询配置。
- `source scripts/env.sh && (cd gateway && go test -race ./...)` 默认跳过真实供应商，运行前确保未设置 NEXUS_SMOKE。
