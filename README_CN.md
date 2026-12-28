<h1 align="center">Ai-Infra · NexusAI</h1>

<p align="center">
  <strong>一个对话接口，管理模型发布、预算与用量。</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · 简体中文
  <br>
  <a href="#快速开始">快速开始</a> · <a href="#控制台">控制台</a> · <a href="#系统架构">架构</a> · <a href="docs/API.html">API 速查</a> · <a href="docs/README.md">文档</a> · <a href="#参与贡献">贡献</a>
</p>

NexusAI 是面向模型接入和评测团队的多租户推理网关与管理控制台，可在本机运行。应用用项目密钥调用 `nexus-chat`，运维人员可以逐步将流量切到新模型、比较质量与费用，并在需要时回退。应用无需跟着修改模型名。

- **管理费用** · 为项目设置配额和日预算，再按请求用量[核对供应商账单](docs/OPERATING_LOOP.md)。
- **验证新模型** · 在两个模型间[灰度分流](docs/ROLLOUTS.md)，根据[评测结果](docs/ROUTE_QUALITY.md)决定是否扩大流量。
- **处理重复问题和长队列** · 按需启用[语义缓存或批处理](docs/INFERENCE.md)，中断后逐项查询结果。

[HTTP API](docs/openapi.yaml) 兼容 OpenAI 文本对话接口的部分功能，支持流式输出。[Kubernetes 实验环境](docs/FLEET.md)独立运行。本机多副本无法抵御宿主机故障。

## 快速开始

**无需供应商账号即可试用网关。** 准备 Git、[Go 1.27.5](gateway/go.mod)、Python 3.10+ 和 curl，在类 Unix 终端执行以下命令。[沙箱](scripts/sandbox.py)编译时禁用了 Go 模块代理，首次运行前需联网下载依赖。

```sh
git clone https://github.com/lirji/ai-infra.git
cd ai-infra
(cd gateway && go mod download)
python3 scripts/sandbox.py --serve
```

保持终端开启。复制输出中的**完整 URL**，包含 `/v1/chat/completions`，不含后面的说明。端口每次随机分配。在另一个终端运行下方命令，按提示粘贴 URL。

```sh
(
  printf 'Sandbox URL: '
  read -r url
  curl -fsS "$url" \
    -H 'Authorization: Bearer test' \
    -H 'Content-Type: application/json' \
    -d '{"model":"nexus-chat","messages":[{"role":"user","content":"hello"}],"max_tokens":16,"stream":false}'
)
```

响应中的 `choices[0].message.content` 应包含 `NexusAI 模拟引擎`。把 `stream` 改为 `true` 可查看以 `data: [DONE]` 结束的事件流。固定令牌 `test` 仅用于沙箱。回到第一个终端按回车即可结束，五分钟后也会自动退出。

## 控制台

![NexusAI 在线调试，可选择流式、单次或批量请求](docs/assets/playground.png)

截图展示 OpenAI 模式的在线调试页。下方本机测试环境使用模拟模型。

<details>
<summary>预览显存规划</summary>

![按上下文长度和并行度估算 KV 缓存显存占用](docs/assets/kv-cache.png)

页面根据输入参数估算显存需求，实际容量需在目标硬件上验证。

</details>

### 启动本机测试环境

请在没有其他 NexusAI 实例或遗留数据卷的机器上使用全新检出目录。不同检出目录共用固定端口和名为 `nexusai` 的 Compose 项目。除沙箱工具外，还需 JDK 21、Maven、用于 Go 竞态检测的 C 编译器、Node.js 24、npm、Bash、OpenSSL 和带 Compose v2 的 Docker。

> **保留启动命令前的环境变量。** 直接运行 `scripts/nexus up` 会选择 OpenAI。若已有 `.local/openai-profile`，即使指定测试标志仍会进入真实模式。真实推理和嵌入可能产生费用。

```sh
scripts/nexus build
NEXUS_TEST_STACK=1 scripts/nexus up
scripts/nexus status
```

脚本生成 `.local/env`，通过 [Compose](compose.yaml) 启动 PostgreSQL 和 pgvector 实例（端口分别为 19432、19433），再在宿主机启动应用进程。Flyway 自动执行[数据库迁移](control/src/main/resources/db/migration)。看到 `NexusAI 已就绪` 即可访问。

1. 打开[控制台](http://127.0.0.1:19104/)，用 `admin` 和 `.local/env` 中的 `ADMIN_PASSWORD` 登录。
2. 选择**研发工作区**，进入**访问密钥**创建项目密钥并妥善保存。等待页面显示**网关已同步**。
3. 在**在线调试**中填入项目密钥，选择**单次**并发送 `hello`，在**请求记录**查看结果。API 客户端使用同一密钥，基础地址为 `http://127.0.0.1:19102/v1`。

执行 `scripts/nexus stop` 停止服务并保留数据。启动失败时运行 `scripts/nexus doctor`，参考[运行手册](docs/RUNBOOK.md)。

<details>
<summary>接入 OpenAI 或创建 Docker 副本</summary>

在已构建的新工作区中，确认没有其他实例或同名 Compose 数据卷，通过环境变量注入 `OPENAI_API_KEY`。依次执行 `scripts/nexus openai` 和 `scripts/nexus status`。[启动脚本](scripts/live.py)首次从模拟模型切换时发布 GPT-4.1。使用**研发工作区**的项目密钥访问 `http://127.0.0.1:19120/v1`。供应商密钥只保留在服务端。

发送请求前请阅读[费用与模型选择](docs/OPENAI.md)。[Docker 副本](deploy/docker/README.md)依赖已初始化的真实工作区，使用独立数据和端口。

</details>

## 系统架构

```mermaid
flowchart TD
    UI["React console"] -->|Admin| Edge["Spring Cloud Gateway"]
    Edge --> Control["Spring Boot control plane"]
    UI -->|Chat| API["Go inference gateway"]
    Client["API client"] --> API
    API -->|Policy and usage| Control
    Control --> DB[("PostgreSQL 16")]
    API -->|Chat| Model["Mock or OpenAI"]
    API -.->|Vector lookup| Vector[("pgvector")]
    Workers["Batch workers"] -->|Claim jobs| API
```

[React 控制台](nexus-console/)将浏览器请求代理到本机服务。[管理网关](edge/)把管理请求转发到[控制面](control/)，由后者管理项目、发布版本和用量账本。[Go 推理网关](gateway/)检查项目策略并解析模型别名。真实模式下，[入口](gateway/ingress.go)通过 19120 将请求分发给 19102 和 19109 两个网关，二者在 PostgreSQL 中共享[批次状态](gateway/shared.go)。共享缓存可选用 [Redis](gateway/layer.go)。

沙箱使用 [Python 模拟引擎](runtime/mock.py)和[测试控制端点](gateway/sandbox_test.go)，不启动控制台和数据库，也不持久化账单。

## 深入阅读

[企业 Agent 技能与离线验收](docs/AGENT_SKILLS.md)

[文档索引](docs/README.md) · [接口契约](docs/CONTRACTS.md) · [监控配置](monitor/) · [部署指南](docs/README.md#部署与恢复) · [测试结果](docs/FLEET_RESULTS.md)

## 参与贡献

运行 `python3 scripts/sandbox.py` 检查网关。全套检查使用 Python 3.10+ 的 `int.bit_count()`。完成全量构建后，执行 [`scripts/ci`](scripts/ci) 检查 Java、Go、Python、[控制台](nexus-console/)和 Prometheus 规则。[GitHub Actions](.github/workflows/verify.yml) 在拉取请求和推送到 `main` 时执行同一套检查，也支持手动触发。

隔离数据库测试会启动临时 PostgreSQL 实例，验证授权快照、并发配额及请求回执。可将 `NEXUS_TEST_PG_BIN` 指向含 `initdb` 和 `postgres` 的目录。本地未指定且未找到发行版时会提示跳过，GitHub Actions 要求此项通过。

提交问题时请注明运行模式、复现步骤和预期结果。提交 PR 时说明改动并附测试结果。分享前请移除密钥、提示词和私有日志。

**许可证** · 仓库尚未声明全项目许可证。复用或分发代码前请先向维护者确认授权。
