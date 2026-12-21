# 技术选型与环境基线

> V1 之后的运行方式见[多副本与集群指南](FLEET.md)，测试结果以[最新逐项验收](FLEET_RESULTS.md)为准。

> 当前版本以 pom.xml、gateway/go.mod 和 nexus-console/package-lock.json 为准。Java 21、Boot 3.5.16、Cloud 2025.0.3、MyBatis-Plus 3.5.17、Go 1.27.5。实际端口和启动参数见[运行手册](RUNBOOK.md)。[Spring Cloud 维护矩阵](https://github.com/spring-cloud/spring-cloud-release/wiki/Supported-Versions)已将 2025.0 列为超出开源支持范围。按指定技术路线保留本地开发版，正式部署前必须核实补丁来源或评估升级。以下为立项时记录。

2026-12-15 设计记录。用户允许 OpenAI 或百炼。以现有 OpenAI API 配置作为首次联调候选，百炼按地域独立接入。下列版本是候选范围，尚未生成构建锁文件。

## 决策与重新评估条件

| 决策 | 选择和理由 | 成本、替代与复查条件 |
|---|---|---|
| D01 先接托管模型 | OpenAI、百炼兼容接口共用文本协议，保留独立能力映射。模拟引擎承担故障注入 | 无 GPU 内部信号，V2 再引入 vLLM 自托管基准。模型详见[接入说明](PROVIDERS.md) |
| D02 管理服务按域组织 | JDK 21、Spring Boot 3.5.x MVC、Spring Security。独立管理网关用 Spring Cloud Gateway Server WebFlux | 维护两种执行模型，事件循环禁阻塞。管理接口按租户二次鉴权。拆微服务需证实独立伸缩或故障隔离价值 |
| D03 独立 Go 网关 | 流式代理、取消、限流独立发布，和未来 Operator 共用 Go 工具链 | 增加跨语言契约成本。若成本过高可用 WebFlux 做相同契约对照，不预设性能优劣 |
| D04 PostgreSQL 16 候选 | 使用唯一约束与条件更新。MyBatis-Plus、业务 Mapper XML、Flyway 版本化迁移，表和列均写注释 | 需要项目独立实例。公共环境已有 MySQL，若改用须先验证迁移、并发和时区语义，只维护一种方言 |
| D05 本地 Compose | 服务名寻址，类型化配置，密钥单独注入。策略版本由平台维护 | 单机故障域。Kubernetes 阶段复用平台发现。出现集中配置需求再评估 Nacos |
| D06 管理控制台 | React、TypeScript、Ant Design，SPA 独立交付 | 只实现真实管理链路，数据经接口和数据库种子。控制台调试不持有供应商密钥 |
| D07 可观测性 | Java Actuator、Micrometer Tracing，Go OpenTelemetry，Prometheus、Grafana | 首版结构化日志关联 request_id 与 trace_id。限制标签基数，采集故障不阻断推理 |
| D08 按需扩展 | V2 共享配额再用 Redis，制品管理再用 S3 兼容存储。业务定时对账需要时使用 XXL-JOB | Kafka 在本地重放吞吐或多消费者需求明确后引入。V3 评估 Kubebuilder、GPU 指标和批调度。V4 按实验选择 Ray、CUDA、Triton |

[Spring Cloud 兼容表](https://spring.io/projects/spring-cloud/)将 Boot 3.5.x 对应到 2025.0.x。兼容矩阵只用于配对。P00 要核实维护期限、补丁来源、BOM、MyBatis-Plus、迁移插件与 JDBC 驱动，实际构建并保存依赖树。如无可接受的维护来源，先记录升级差异再定版本。

### 控制面 HTTP 调度补充（2026-12-21）

控制面在 JDK 21 上通过 Spring Boot 的 Tomcat 定制器启用每请求虚拟线程。Spring 全局线程开关沿用原值。后台投递、清理和汇总使用各自的有界平台线程。身份和追踪由同一请求栈上的 Spring Security 与 Micrometer 管理。请求合并只共享同一次读取的结果或错误，不复制事务、数据库连接或自定义业务上下文，未新增 TTL 依赖。

本机启动时若未指定两个 JVM 参数中的任意一个，在初始化虚拟线程调度器前设置 `jdk.virtualThreadScheduler.parallelism=4` 与 `jdk.virtualThreadScheduler.maxPoolSize=8`。这两个参数影响同一 JVM 的虚拟线程，显式配置任一参数即完全沿用启动配置。Tomcat 的 HTTP/1.1 连接上限为 768，包含空闲连接，最多复用 512 个空闲请求处理器。数据库和项目准入保留各自上限。切回平台线程时，保持 Spring 全局虚拟线程关闭并传入 `--nexus.http.virtual-threads=false` 或 JVM 选项 `-Dnexus.http.virtual-threads=false` 后逐个滚动重启，最多 256 个工作线程、768 个排队任务。

更换 JDK、JDBC 驱动、追踪组件或引入新异步执行器后，重新检查固定阻塞、身份与追踪隔离以及尾延迟。压测与回退依据见[发布后统一审查](POST_RELEASE_REVIEW.md#五个全新库交叉验证)。

## 本机观察与准备

| 检查项 | 当次观察 | 启动前动作 |
|---|---|---|
| 平台 | macOS arm64，JDK 21.0.11 已安装，Maven 3.9.12，Node 24.12.0，Python 3.14.5 | 验证 Maven 实际 JDK，锁 Node 包管理器和 Python 独立环境。模拟环境与 GPU 镜像分开 |
| Go | 当前 shell 找不到 go | 安装或采用固定版本构建容器，验证 go test 与竞态检查 |
| 容器 | Docker 可响应，Compose v5.8.1 | 检查镜像架构、端口和独立卷，禁止复用其他项目业务库 |
| 公共组件 | dev-infra 容器列表可见 MySQL、Redis、Kafka，未见公共 PostgreSQL | V1 暂定独立 PostgreSQL，V2 复用 Redis 前核实隔离、容量和访问权限 |
| 凭证 | 只检查变量是否非空，OPENAI_API_KEY 存在，DASHSCOPE_API_KEY 和 BAILIAN_BASE_URL 未见 | 身份归属、API 余额、可用模型、出口地址均未验证，不自动复制到容器 |

## 计划连接清单

| 连接 ID | 配置入口 | 权限与检查 |
|---|---|---|
| local.platform.db | DB_URL、DB_USER、DB_PASSWORD | 迁移与运行账号分离，业务账号限项目 schema，检查迁移版本与连接池 |
| local.control.internal | CONTROL_URL、CONTROL_SERVICE_TOKEN | 网关只读授权策略、追加自身用量。跨主机需 TLS 和服务身份 |
| local.mock | MOCK_BASE_URL | 仅开发网络允许，检查首块、结束帧和取消计数 |
| provider.openai / provider.bailian | [供应商映射](PROVIDERS.md) | 仅推理网关实例按渠道注入，联调探针手动开启 |

端口、账号、镜像摘要与实际健康检查命令在 P00/P01 落地后补录。禁止提交明文凭证。
