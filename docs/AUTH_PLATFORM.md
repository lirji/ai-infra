# Ai-Infra 接入 auth-platform 详细设计与实施计划 V2

2026-12-16 · 实施基线 · Ai-Infra 9bcb9f0 / auth-platform ebda21e

## 建议与边界

先让一个试点租户的只读成员通过 Casdoor 登录，仍由 Ai-Infra 控制项目授权。再接入 auth-platform 的治理接口，对比两边判定。差异解释清楚、撤权和故障演练通过后，按租户和动作启用中央授权。首个可独立交付的成果是统一登录。只需要统一登录时可以停在第二阶段。

本方案假设目标是控制台人类账号。推理 API Key、控制面内部服务令牌、推理请求计费与调度不接入交互登录。只在隔离实例实施试点，共享部署、用户、权限、密钥均不变。试点应用名 ai-infra、环境 local、首个动作 MONITOR 均为建议值。

## 现状和接入前提

| 已核对的事实 | 对方案的影响 |
|---|---|
| Ai-Infra 的 Enterprise.tsx 已使用授权码、PKCE、nonce，回调为控制台 origin 加根路径 /。src.tsx 用访问令牌换取 Nexus 会话 | 保留现有入口、回调和会话体验。不能照搬 auth-console 的 /callback |
| Enterprise.java 要求受众与客户端分离且校验 azp 或 client_id。平台登录手册描述的 Casdoor 受众为客户端 ID | 先验真实令牌。独立 Casdoor 校验配置，保留既有通用 OIDC 严格规则，禁止仅删除受众限制 |
| 本机公开发现接口返回 http://localhost:8000 和 S256。Ai-Infra 明文仅允许 127.0.0.1。历史治理候选端口 18090 本次连接失败，治理验收容器已退出 | 不能原样填入现有配置。隔离环境优先统一 HTTPS 地址，确保浏览器、容器、发现文档和令牌 issuer 一致。不可只替换主机名 |
| 平台治理验证器要求固定发行方、用途 tokenType=access-token 和实时 introspection。平台兼容性记录指出候选 v4.11.0 曾未拒绝不匹配的 redirect_uri | 先复核目标镜像与配置。未证明回调、用途和撤销负例通过前，保持隔离，不切换共享登录。历史结果不代表当前运行镜像 |
| ConsoleSessions 只存会话校验信息。治理 SDK 需要独立服务凭据和用户访问令牌 | SSO 阶段保持现有会话。中央判权前单独设计令牌保管，不能把本地 login、sub 或 Nexus 会话当作上游令牌 |
| Api.java 既有共用授权入口，也有直接读权限的工作区、心跳分支。TenantApi 独立处理成员写入 | 仅改菜单或单个拦截点无法覆盖全部操作。需要逐个盘点入口及旁路 |

## 目标分工

| 事项 | 权威与处理方式 |
|---|---|
| 用户身份 | Casdoor 签发。用 issuer + sub 显式绑定本地 login，禁止按邮箱、同名账号或 groups 自动提权 |
| 租户与组织 | 服务端维护本地 tenant code 到中央 tenant UUID、应用和环境的唯一映射。首期一个组织和一个试点租户。owner 是组织信息，不等于本地 OWNER 角色 |
| 角色与授权 | 试点初期在 Ai-Infra 写入。中央接管后，已迁移动作只在 auth-platform 维护授权，Ai-Infra 显示来源、范围、状态与管理入口，禁止两端同时编辑同一授权 |
| 资源与限制 | 项目归属、停用、授权期限、密钥所有权、有效期上限、预算、发布校验仍由 Ai-Infra 执行。任何一项失败即拒绝 |
| 审计 | 关联 requestId、中央 decisionId、租户、项目、动作、结果和策略版本。日志不含令牌、Cookie、密码和服务凭据 |

## 接入路径

### 一、统一登录

1. auth-platform 为试点建立独立公开 PKCE 应用，登记精确回调和允许来源，关闭不需要的授权方式。核对签名算法、JWKS、issuer、aud、sub、exp、tokenType、组织、客户端声明及真实请求头大小。先用隔离账号完成正反例。
2. Ai-Infra 保留 /admin/v1/sso、企业单点登录和 /admin/v1/session?bootstrap=true。优先复用现有通用模式。若令牌只支持同受众，增加显式 Casdoor 模式，固定发行方、应用、组织、令牌用途和有效期，并做服务端活性验证。无法可靠区分 ID Token 和 Access Token 时停止接入。模式和组织纳入 ConsoleSessions 的配置指纹。
3. 新成员沿用“绑定企业新账号”。已有账号先生成只读映射清单，校验唯一性及原有项目、密钥和审计归属。存量绑定另做带版本校验和审计的管理操作，冲突拒绝，绑定后失效旧会话。现有 digest 查询会禁用已绑定账号的本地密码，因此保留单独的受控应急管理员，禁止自动恢复旧密码。
4. 明确单点退出范围。当前退出只撤销本地会话。SSO 阶段上游停用对已建立会话可能延迟至令牌过期，试点建议短令牌并演练紧急本地撤权。要求下次请求立即生效的租户需先完成实时校验。

### 二、中央判权

优先复用 WMS 已采用的治理服务及 CentralAccessClient，固定 SDK 源码版本和 CI 构建来源。服务端接入 /internal/governance/v1/context/resolve、/access/navigation、/access/scope-plan、/access/check-resource（后面三项同属 /internal/governance/v1）。使用服务 Bearer 和 X-User-Access-Token，边缘丢弃浏览器伪造的内部头。客户端不访问治理内部接口，不直连 SpiceDB。

跨请求令牌建议采用控制面专用加密保管。在现有共享 PostgreSQL 里以独立表保存按会话绑定的密文、密钥版本和最早失效时间。使用带认证的加密，密钥独立托管，绑定工作区、会话、主体与发行方。两个控制节点均能恢复，只有调用治理服务时短暂解密。退出、解绑、到期、撤销及会话淘汰同步清理，不存刷新令牌。先评审密钥轮换、数据库恢复和泄露影响。若不能批准保管，停留在 SSO，另评估平台签发短期委托凭证。不得以服务身份代替用户判权。

| Ai-Infra 动作 | 拟定中央能力 | 资源及约束 |
|---|---|---|
| MONITOR | project.monitor | 指定项目，先覆盖运行只读及列表 |
| BILLING | project.billing.read | 指定项目，聚合与导出同范围 |
| WORKSPACE | project.workspace.use | 工作区及调试，仍检查预算与模型状态 |
| KEYS | project.key.issue / project.key.revoke | 分开签发、撤销。校验本人所有权和时限 |
| RELEASE | project.release | 指定项目，保留发布前置条件 |
| MEMBERS、TENANT、SYSTEM | 首期保留本地管理 | 独立评审委派、平台级操作与应急路径 |

能力名称需经中央目录发布。项目由 Ai-Infra 注册稳定资源标识，包含租户命名空间。列表按中央范围和本地项目归属在查询前求交，再分页统计。仅指定项目不自动覆盖新增项目。现有“全部项目含未来新增”必须显式建模并验证，禁止把空范围当成全部。角色隐含动作按服务端展开后逐项对照。

每次请求在数据库写事务前完成远程判权，事务内复核项目归属和本地状态。禁止跨请求缓存允许结果。单独处理控制台高频轮询，复用同请求判定、限制等待和并发、监测延迟。推理数据面不增加远程 IAM 调用。中央撤销密钥权限后，既有密钥需按原规则处理，设计可靠事件或增量对账、幂等撤钥和网关同步确认。撤销链路未通过前不迁移 KEYS。

### 三、灰度与回退

- local 沿用本地授权。shadow 仅比较相同身份、租户、动作和资源的两份结果，不影响现有响应。区分中央多放、少放、待投影、依赖不可用。
- enforce 先要求中央和原本地授权同时允许。纳入试点的身份和动作覆盖全部可用认证路径，禁止 Basic 或旧会话绕过。未映射主体明确拒绝。无效身份 401、明确拒绝 403、依赖或投影不可用 503。不得在错误时改走本地放行。
- 中央成为唯一授权写入口前冻结对应本地写入，导出差异并核对授权、撤销、有效期和历史记录。分离本地业务约束与旧角色授权后才移除双重判定。界面沿用“租户与权限”，显示授权来源及最后核验状态，失败清空过期菜单。
- 发生越权立即关闭受影响入口并撤销会话，保留审计。SSO 回退恢复旧配置并作废试点会话。中央回退先冻结变更，将新增撤权同步至本地，核对无权限扩大后才人工切换。无法确认时维持拒绝。已撤销的密钥不恢复。

## 实施计划和验收

以下为单人有效开发时间预估，按阶段独立交付，不包含身份源修复、外部审批、生产发布及观察等待时间。

| 阶段 | 预估 | 工作与通过条件 |
|---|---:|---|
| P0 兼容验证 | 1–2 人日 | 固定镜像与版本，检查治理服务、授权码和 PKCE。合法登录通过，错误回调、错误 verifier、重放、错误应用、ID Token、停用账号均拒绝。输出脱敏兼容表和是否继续的决定 |
| P1 单点登录 | 2–3 人日 | 配置独立应用，适配 Enterprise、会话指纹和已有绑定。一个新只读用户仅能访问指定项目。未绑定、跨租户、过期、退出、双节点切换、原本地及通用 OIDC 回归通过 |
| P2 治理基础 | 3–5 人日 | 评审令牌保管并验证轮换、清理和故障拒绝。固定 SDK，发布试点目录，核对身份、项目和存量映射。缺少凭据或映射时不可放行 |
| P3 影子比对 | 2–3 人日 | MONITOR 覆盖列表、详情、直链及重复请求。建议至少观察 24 小时，补齐低频负例。未解释差异为零，延迟和错误率满足试点前约定预算 |
| P4 只读强制 | 2–3 人日 | 一个租户开启 MONITOR。验证撤权、跨租户、投影滞后、中央断网、旁路、界面提示和回退。通过后再纳入 BILLING |
| P5 写权限扩展 | 另估 | 逐项迁移调试、发布、密钥，演练撤钥和网关确认。逐项决定是否交给中央管理，平台管理员最后评审 |

**首个里程碑约 3–5 人日，中央只读试点累计约 10–16 人日。** P0 失败只交付兼容差异与修复清单。生产前另行确认域名、应用、组织映射、应急账号、撤权时限、服务容量和发布窗口。

## 实施契约

### P0 与 P1 的独立交付

先构建 auth-platform-server，使用平台的 governance-test-db、governance-casdoor-isolation 和 governance-casdoor-fixture 在独立 PostgreSQL 和回环端口签发测试身份。记录镜像摘要、发行方、令牌用途、受众形状和测试结论，不持久化到仓库任何身份原文。分开记录服务端身份适配、浏览器闭环和共享切换三项结论。兼容性失败时继续做隔离适配，暂停共享切换。

本次第一批实现只允许隔离试点。控制面用 Spring Security 校验签名、时间、用途和固定客户端，再用平台的 context/resolve 验证用户活性和中央成员资格。平台已执行版本、签名和 introspection 校验，无需将 Casdoor 管理密钥分发给 Ai-Infra。试点以中央组织为控制台入口边界，组织下项目由本地授权决定。仅为专用账号创建一个本地只读项目绑定。禁止复用共享管理员或向现有账号批量授予项目。

| 配置 | 试点约定 |
|---|---|
| NEXUS_OIDC_MODE | 缺省 oidc，原逻辑不变。auth-platform-pilot 仅用于回环联调，未知值启动失败 |
| NEXUS_OIDC_ISSUER / CLIENT / AUDIENCE | 试点为 http://localhost:18090 和独立应用 ID，受众仅含该 ID。通用模式继续要求受众分离 |
| NEXUS_AUTH_URL | 试点治理服务根地址 http://127.0.0.1:18091 |
| NEXUS_AUTH_TENANT / NEXUS_AUTH_ORG | 中央租户 UUID 与 Casdoor 组织精确匹配，不从浏览器接收 |
| NEXUS_AUTH_SERVICE_TOKEN | 独立服务凭据，环境注入。服务标识 ai-infra-control，应用 ai-infra，环境 isolated。仅绑定 context.resolve |

1. 浏览器只读 GET /admin/v1/sso。沿用现有 PKCE、state、nonce，回调路径为 /。首次 POST /admin/v1/session?bootstrap=true 使用用户 Bearer 及 X-Nexus 头。Edge 调 /admin/v1/identity 后原样转发，Control 独立认证。两个入口都不信任外部身份头。
2. Control 向治理服务 POST /internal/governance/v1/context/resolve。Content-Type 为 application/json，Authorization 为服务 Bearer，X-User-Access-Token 为原始用户访问令牌。请求体仅含 tenant_id。验证 HTTP 200、HUMAN、tenant_id、application_id、environment、caller_service_id、principal_id、membership_id 和正数 membership_generation。连接和请求设截止时间，限制并行，禁重定向。身份无效 401，治理故障 503，未绑定拒绝。中央成员拒绝在登录处按身份不通过处理，登录成功后的本地项目拒绝保持 403。
3. 身份以本地 enterprise_identity 的 issuer 和 sub 解析。沿用 FEDERATE 原子创建，不修改现有表。试点会话寿命取令牌剩余时长和 5 分钟较小值。每次请求按现有机制重查本地绑定及项目，旧会话不能续签。试点期间中央停用在新 Bearer 校验时立即生效，已签会话最迟 5 分钟后失效。要求实时撤权的业务不能启用此阶段。
4. 关闭试点恢复原设置并重启所有控制面，撤销试点会话和本地试点成员，核对无密钥。回退不改共享身份源。没有全量登录切换、自动开户、管理员授予或密码迁移。

### P2–P5 开发拆分

| 交付单元 | 实现与数据契约 | 必须覆盖的失败路径 |
|---|---|---|
| P2a 会话凭据 | 新 Flyway 版本，按 SessionMapper 现有工作区和摘要联合键关联，一对一外键级联删除。列含密文、随机 nonce、密钥版本和过期时间。采用 AES-GCM，关联数据绑定会话与主体，密钥不落库。创建和清理进入现有会话事务 | 回档、跨工作区、旧密钥轮换、篡改、并发退出、节点切换、密钥不可用 |
| P2b 注册和发布 | 平台侧登记服务、目录、中央组织成员、能力、项目资源和策略。映射唯一键为环境、应用、本地租户、项目。资源 ID 由服务端根据映射生成。发布版本和撤销状态可查询 | 重复发布、跨租户重名、过期成员、投影未完成、资源误删 |
| P3 只读对照 | Control 的项目权限入口、Api 中工作区相关直接判断、租户项目列表、监控页与导出建立逐项路由清单。requestId 关联本地动作、中央决定和耗时。按原因汇总差异，不记录主体为指标标签 | 本地拒绝中央允许、相反方向、空范围、超时、列表统计泄漏 |
| P4 强制只读 | 使用 CentralAccessClient.scopePlan，按租户、动作、资源类型及策略有效期验证响应。仅支持已实现的指定项目范围，未知规则拒绝。本人可见导航由 GET /admin/v1/tenancy 的 permissions 反映。切换单位为服务端租户加动作 | 客户端伪造项目、直接深链、旧会话、Basic 旁路、两节点配置不一致、断网及恢复 |
| P5 写操作 | 先 WORKSPACE，再 RELEASE，最后 KEYS。撤销事件以租户、授权版本和主体去重，重复执行不得重发密钥。对账确认网关已应用目标版本，异常期间冻结相关操作 | 并发撤权、提交后响应丢失、重复投影、网关落后、密钥越期 |

每阶段完成后核对 scripts/ci、隔离数据库与真实 HTTP 结果。真实浏览器验收需覆盖桌面和手机，退出后刷新不能恢复，失败提示可重试。正式域名、证书、组织、SDK 版本、密钥托管及生产发布独立审批。

## 核对依据

- 本仓库的 [登录组件](../nexus-console/Enterprise.tsx)、[控制面验证](../control/src/main/java/ai/nexus/Enterprise.java)、[会话实现](../control/src/main/java/ai/nexus/ConsoleSessions.java)、[租户契约](TENANCY.md)和 [项目校验](../control/src/main/java/ai/nexus/Api.java)。
- auth-platform ebda21e 的 docs/design/wms-auth-integration/CONTRACTS.md、auth-platform-governance/README.md、docs/implementation/oa-auth/phase-1/CASDOOR_COMPATIBILITY_UPGRADE.md、GovernanceContextController、InternalContextService 和 CentralAccessClient。
