# Ai-Infra 进度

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
