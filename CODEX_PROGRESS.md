# Ai-Infra 进度

2026-12-15｜模型灰度与回退

- GitHub 拒绝推送工作流，缺少 workflow 授权。保留本地 feat/verify-ci 的 1ac148c 和 docs/ci/verify.yml 模板。未触发远程 CI 或部署。
- 同渠道按密钥稳定分流，最近五条候选有效结果中失败三条会自动回退。Go、控制面、价格快照、管理页面和独立前端 main a4f1e95 已联调。scripts/verify 完整通过，包含旧网关兼容、重复上报、浏览器灰度和恢复。
- 真实 mini 与 GPT-4.1 分别命中稳定版和候选版。早期 nano 请求返回 404，当前账号不支持该模型，保留当天未知预留。已恢复 mock-chat 并撤销测试密钥。详情见[操作手册](docs/ROLLOUTS.md)和[逐项验收](docs/FLEET_RESULTS.md)。

2026-12-15｜预算与网关治理

- 网关、控制面与数据库 V4 已联调，独立前端 main 为 f8ceca2。两个工作区恢复 mock-chat 和轮询。日预算默认 0，未额外指定金额上限。
- 八路预算竞争、双进程配额、429 隔离与恢复、分段耗时和跨项目查询、Go 竞态、桌面与手机、重启恢复及 14 个 Grafana 面板均已验证。OpenAI 两次请求已结算。详见[实测](docs/FLEET_RESULTS.md)和[手册](docs/GOVERNANCE.md)。
- 后续需在明确负载下复测延迟分位数与预算汇总开销。当前上游熔断、路由样本均为进程内状态，未部署生产或跨机追踪服务。

2026-12-15｜OpenAI 费用与缓存

- 研发工作区普通、流式各一条已入库。共 22 输入、0 缓存、2 输出，按标准文本价估算 0.0000120 美元。恢复 mock 并撤销临时密钥。独立前端 main 为 2eda878。
- 数据库回滚验证非零折扣与未知明细，浏览器桌面和手机宽度通过。check、recovery、Go 竞态及监控验证通过。真实长前缀命中尚未验证，见[实测](docs/FLEET_RESULTS.md)。

2026-12-15｜OpenAI 专用联调

- 按最新要求，后续真实模型使用 OpenAI，不再运行 Qwen。已有其他渠道兼容代码和历史记录保留。常规启动仍使用 mock。
- `scripts/nexus openai-probe` 两次真实请求均通过，结果见[实测记录](docs/FLEET_RESULTS.md#openai-联调)。长前缀缓存测试须另定请求规模和额度。

2026-12-15｜多副本、集群与硬件实验

- V1 已补验 OpenAI 普通响应、Prometheus 三目标和 Grafana 十面板。运行时仅启用 mock。百炼无地域配置和 Key。
- P10、P11、P13 本机核心路径通过，含双进程配额竞争和浏览器操作。P12 已验证本地 Ollama 的 qwen3:8b，测试完成恢复 mock-chat。前端独立提交 c57259f，根仓库同步完整文件树。
- P20–P23 在 Docker Desktop 专用 nexus-lab 验证单服务编排、滚动失败、扩缩容和写入权切换。后台协调器与本地服务运行中。监控、协调器与主栈分别启停，见[运行指南](docs/FLEET.md)。
- P30–P33 已跑前缀路由和单设备 Metal 实验。结果与每项边界见[验收记录](docs/FLEET_RESULTS.md)。本机无 Kubernetes 可分配 NVIDIA GPU，不可把合成实验当多卡验收。
- 后续外部工作为百炼验证、具备设备后的 vLLM 与 SGLang 同权重对比、多卡和真实 PD 基准。不得自动付费租用 GPU 或改动生产集群。
