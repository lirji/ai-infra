# 托管模型接入与额度控制

> 当前研发工作区使用 [OpenAI 真实模式](OPENAI.md)。下文涉及 mock、模拟副本和两次调用限制的步骤仅适用于独立测试环境或旧版冒烟。真实工作区使用 scripts/verify --live。

> V1 之后的运行方式见[多副本与集群指南](FLEET.md)，测试结果以[最新逐项验收](FLEET_RESULTS.md)为准。

> 现有实现以[运行手册](RUNBOOK.md)为准。模型 ID 固定，未使用 OPENAI_MODEL 或 BAILIAN_MODEL 覆盖。隔离自动冒烟仅在单独授权联调时进入 gateway 目录，显式指定 NEXUS_SMOKE=openai 或 bailian 运行 go test -count=1 -run '^TestLive$' -v。该操作会消耗额度，不属于常规回归。网关正常启动不继承供应商密钥。

首版以纯文本 Chat Completions 为公共子集。对外模型别名固定为 `nexus-chat`。每次发布绑定一个渠道和一个远端模型 ID，保留发布版本。默认开发配置使用 mock，真实联调首选 OpenAI。切换到百炼要显式发布，不能因超时、429 或余额不足自动切换供应商。

| 渠道 | 远端模型候选 | 服务端配置 | 约束 |
|---|---|---|---|
| openai | [gpt-4.1-mini](https://developers.openai.com/api/docs/models/gpt-4.1-mini) 、[gpt-4.1](https://developers.openai.com/api/docs/models/gpt-4.1) | OPENAI_API_KEY，官方基址 `https://api.openai.com/v1` | 核对实际账号模型访问权与项目限额。只用指定官方出口 |
| bailian | qwen-plus | DASHSCOPE_API_KEY、BAILIAN_BASE_URL、BAILIAN_MODEL | 依[百炼兼容说明](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope)核对地域、工作空间及 Key，基址止于 /compatible-mode/v1，不推断地域 |
| mock | mock-chat | MOCK_BASE_URL | 可控分片、超时、限流、断流和缺失用量，不访问公网 |

## 适配规则

- 网关只接受逻辑别名，服务端解析上游。移除客户端 Authorization、租户头和目标地址，重建上游认证。禁止重定向、透传任意供应商参数或打印原始上游错误。外部通道与内部模拟服务使用不同出口白名单。
- 按渠道验证 system/user/assistant 文本消息、stream、输出上限字段和流式 usage。平台 max_tokens 映射到 OpenAI max_completion_tokens 或百炼 max_tokens，先用固定样本验兼容性。工具、图片、推理参数和 Responses API 暂不承诺。
- [OpenAI Chat API](https://developers.openai.com/api/reference/resources/chat) 的流式用量可能单独到达且 choices 为空。解析器保留该帧，中断缺失时标为 UNKNOWN。百炼独立验证字段与结束帧。不得把估算值当供应商账单。
- 明确分开平台租户 Key 和服务端供应商 Key。供应商密钥仅由网关按凭证引用读取。远端模型、访问地域或供应商变化需审计。敏感数据默认禁止外发，真实冒烟只用合成文本。

## 首次真实联调建议

1. 确认项目专用凭证、目标账号、模型、地域和可用额度。显式开启单渠道冒烟，默认关闭 SDK 自动重试，禁止后台有偿健康探测。
2. 单并发，单次运行最多两次真实请求，每次输入只含固定短句“请只回复 OK”，输出上限 32 Token。一次普通、一次流式。限制落在网关出站前，失败也占次数。该上限不等于货币预算。
3. 记录渠道、模型版本、请求标识、状态、首个文本增量耗时、总耗时、用量来源和结束原因。验证别名回写、无密钥或内容日志。任一失败停止，先核对原因。
4. 取消、重放、并发压测和异常注入全部在 mock 完成。正式压测另设额度和场景。若只有一家通过，只标明该家已验证。百炼切换前必须补做相同探针。
5. 结束后关闭真实出口，恢复 mock 发布，确认新增真实请求计数不再增长。若需要货币估算，使用对应区域和时点的输入、输出及缓存价格版本分别计算。

云端只能验证客户端可见的延迟、返回与上报。关闭 HTTP 连接无法证明供应商已停止计算或计费。
