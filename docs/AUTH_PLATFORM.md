# Ai-Infra 接入 auth-platform 详细设计与实施计划 V5

2026-12-20 · 实施基线 · Ai-Infra c24f0f0 / auth-platform e71b86a

## 2026-12-20 本机日常入口

[原生控制台](http://127.0.0.1:19104/) 和 [Docker 运维入口](http://127.0.0.1:19204/?standby=1) 已选择 `auth-platform-local`。两个入口共用本机独立的 Casdoor、auth-platform 和 SpiceDB。它们与已有 WMS、其他组织、生产和 18090 隔离验收环境互不共用账号或密钥。控制面和会话库仍分别独立。下方 V5 记录原试点基线与扩大迁移范围的条件。

- 首次访问自动跳转 Casdoor。已有同组织会话时自动回到原入口。普通用户的密码只在 Casdoor 输入。点击「退出登录」会清空本页数据，通知同一浏览器的两个本机控制台退出，先请求撤销 Nexus 会话，再退出本机 Casdoor。再次登录需要重新认证，可直接切换账号。退出不会注销其他设备或独立的应急密码会话。
- 本机全权限账号为 **`nexus-admin`**。初始密码保存在 `.local/nexus-sso/platform.password`，在仓库根目录运行 `pbcopy < .local/nexus-sso/platform.password` 即可复制。从观察员切换时，先点「退出登录」，再点「使用 Casdoor 登录」。成功后控制台显示「平台管理员」。
- 此账号在 Ai-Infra 中使用独立的 `@<Casdoor sub>` 标识，拥有全部启用项目的租户、成员、账单、监控、工作区、密钥、发布及系统权限。应急入口仍记录为 `admin`。升级前的日常管理员会话需要重新登录。已停用租户只保留租户管理。受控租户仍需中央监控授权，当前覆盖项目 6，截止时间见 `.local/nexus-sso/platform.grant` 第二行。以后在该租户新增项目需另外登记监控范围。该身份在 Casdoor 中是普通用户。
- 本机组织 `nexus` 已创建 `nexus-viewer`，初始密码仅存于本机私有目录 `.local/nexus-sso/viewer.password`。仅分配 `nexus-sso` 租户“运行观察”项目的 VIEWER。中央指定资源授权期限为 365 天，截止时间在 `.local/nexus-sso/grant` 第二行。到期需重新评估，启动脚本不自动续期。
- 签发方为 `http://127.0.0.1:18190`。只接受固定应用、组织和用途的访问令牌。浏览器经授权码、PKCE 与 nonce 建立 Nexus 会话，最长受一小时访问令牌有效期限制。每次请求通过本机 18191 复核中央成员和代际，并检查本地绑定与项目状态。新租户的 MONITOR 取中央范围与本地项目授权交集。其他租户和动作仍在本地授权。未按姓名或邮箱迁移旧账号。
- 管理员在 Casdoor 创建用户并在 auth-platform 开通成员，再通过「租户与权限」的「绑定 Casdoor 账号」填写用户 ID 与本地项目范围。绑定只创建新账号。历史同名账号需要独立核对归属。监控受中央管控时还须在中央授予对应项目。只改本地角色不会扩大中央范围。
- [原生应急入口](http://127.0.0.1:19104/?emergency=1) 和 [Docker 应急入口](http://127.0.0.1:19204/?emergency=1) 只允许原有本机 admin。Casdoor 故障时无需停用统一认证。普通本地密码、已签发的普通密码会话及本地账号创建均被拒绝。管理员也不能绕过受控项目的监控检查。已运行的旧登录页面需要刷新。

### NexusAI 登录外观

两个控制台的统一登录都由本机 Casdoor 的 `admin/nexus-console` 应用提供。浏览器直接从该应用读取内嵌图标和 [登录样式](../deploy/sso/login.css)。应急登录仍由各自控制台提供。首次开通自动带入样式，已有应用无需重新开通。

- 在项目根目录执行 `python3 deploy/sso/branding.py apply`，随后从控制台入口重新打开登录页。已登录的浏览器可能直接跳回控制台，可使用独立浏览器上下文查看。
- 使用同一版脚本和样式执行 `python3 deploy/sso/branding.py restore`，恢复初始空配置。更新到另一套样式前，先用旧版本恢复。两条命令都核对应用、组织、客户端和原值，遇到未知定制会停止。
- 复验桌面、手机、明暗主题、语言切换和登录后返回原端口。账号与令牌由 Casdoor 管理，样式脚本不读写密码、签发配置、权限或回调地址。

### 退出与故障恢复

日常访问固定使用 [主控制台](http://127.0.0.1:19104/)。旧的 19204 收藏夹在启动登录前回到主站，只保留简单页面路由，丢弃查询参数。显式运维入口、应急登录、授权回调和退出恢复留在原端口，两侧会话独立。主站不可用时不自动接管预算。管理员在租户页面保存授权后，同源标签收到失效通知并从服务端重读权限。聚焦、业务请求被拒以及原周期检查也会触发身份复核。权限变化后旧页面和查询缓存一起卸载。

两个本机入口通过同主机 Cookie `nexus_sso_exit` 通知退出，内容只有退出状态和随机编号，最长保留一天，不参与认证。每个活跃的 Casdoor 标签页清除当前项目、会话标识、OIDC 临时状态、告警记录、控制台布局和主题，并尝试撤销本页会话。浏览器后退恢复页面时重新验证。新登录会检查授权流程开始后是否发生退出，拒绝过时回调。

先发起 `DELETE /admin/v1/session`，再由浏览器携带本机身份站点 Cookie 向固定签发方 `POST /api/logout`。反过来操作会让控制台撤销请求失去有效身份。网络中断时页面显示「重试退出」，统一退出未确认期间两个入口均暂停自动登录。本页仅将待撤销标识写入 sessionStorage 的 `nexus.revoking`，刷新不能用它进入工作区。联网事件触发重试，页面打开时每 15 秒重试，也可手动重试。关闭标签页会丢失尚未完成的本地重试任务，可在个人中心下线遗留的控制台会话。退出请求收到 401 时，边缘服务只删除与本次退出标识配对的 HttpOnly Cookie。普通读取失败或 503 不删除凭据。其他站点的 Cookie、浏览器密码管理器和无关存储不受影响。

### 个人中心与权限

`GET /admin/v1/account` 默认沿用完整响应。`view=summary` 只返回本人资料和最近 24 小时最新一条安全提醒。`view=devices` 追加当前有效设备，`view=history` 追加最近 100 条个人活动。三种视图均要求当前工作区的有效配对会话。平台审计仍使用单独的受限接口。后台仅轮询摘要，设备与活动按标签页加载，关闭抽屉后停止读取明细。

- 在项目选择器旁点击个人中心，可设置当前工作区昵称和头像，查看本人的实时项目授权。Casdoor 用户可进入身份站点修改密码、资料或绑定验证器。请确认站点显示的账号，完成密码验证、扫码、动态验证码验证和恢复码保管。应急账号密码沿用部署凭据管理。
- 在线设备按控制台会话列出登录时间、到期时间、最近活动、浏览器、系统和接入端所见 IP。回环代理可能只显示本机地址。最近活动按分钟更新。可下线单个会话或退出同一工作区内本人的其他会话。操作立即撤销相应控制台凭据。上游 Casdoor 仍可独立登录，失窃设备还应在身份站点终止登录或停用账号。
- 登录日志显示最近 100 条控制台活动，包括拒绝身份、缺少授权、下线与退出。身份站点内输入的密码和 MFA 失败由 Casdoor 单独记录。平台管理员可在全站审计页查看当前工作区的记录。新环境依据此前 30 天内的地址、系统和浏览器类别判断。24 小时内有新环境或应急锁定时，个人中心显示提醒。每个工作区共用应急失败计数，15 分钟窗口内失败 5 次锁定 15 分钟。登录成功清除未锁定计数。
- 到期前两分钟提示重新认证。仅恢复仍获授权的项目和站内页面路径，不保留查询参数和表单。当前项目被收回时清除项目数据，切到第一个可访问项目。登录回调无授权时可点「切换账号」退出身份站点。
- 「租户与权限」支持按成员预览本租户已生效项目和动作。受控监控还必须由本人通过中央核验，可在其个人中心查看最终结果。角色可分别授予签发、交接、撤销本人密钥，或登记、发布及回退模型。整组 KEYS 和 RELEASE 维持原有含义，整组已选时同时选细项不会缩小权限。细分授权自动包含工作区和监控，项目和时间限制仍按成员配置执行。修改角色会撤销关联成员的密钥。
- 版本 V35 新增个人展示、登录事件与应急保护表。仅控制台会话可访问 `/admin/v1/account`。设备管理使用公开编号，服务端拒绝操作本人当前会话或他人设备。已有的平台会话管理保留强制下线和操作审计。

本机的中央身份复核与监控查询均限制并发。高峰时最多额外排队 8 个请求，每次最多等待 400 毫秒。只读身份复核在明确收到 502、503、504 且没有 Retry-After 时，可在原三秒预算内重试一次。身份拒绝、签发、写入和撤销不适用这项重试。服务故障不会退回到旧授权。

### 部署与复验

退出时清理失效 Cookie 需要同步更新原生和 Docker 的 edge 服务。两端入口已支持交接时，按[管理入口换版](../deploy/docker/README.md#管理入口换版)分别更新。`roll-identity` 只更新站点和控制面。无参数的 `scripts/web-build` 与 `deploy/sso/build` 分别把原生站点、Docker 站点与身份包写入 .local/web-release 的候选文件，构建不切换入口。首次启用时按下方顺序安装。后续更新使用 `scripts/roll-native-control` 和 `scripts/docker-openai roll-identity`。后者持有预算互斥锁，每个控制面独立完成认证方式、策略同步和入口就绪检查，再核对签发方及两份挂载的 JAR，最后发布。Web 在变更前使用候选镜像预检 Nginx 配置。镜像与挂载兼容时复用现有容器，配置散列一致且重载出现新工作进程才允许换页。首次接入或需要替换 Web 容器时保留维护窗口。保留上一版本的静态文件供已打开的页面加载，验证失败恢复原入口。仅更新身份配置时可复用已发布版本。复验脚本默认调用 Chrome，已安装 Playwright Chromium 时也可设置 `NEXUS_TEST_BROWSER=bundled`。

仅适用于本机 Docker Desktop、已初始化的原生及 Docker 双控制面、相同项目编号及可用的本地 Java 镜像。宿主只绑定回环。所需 auth-platform 源码及构建产物固定至 e71b86a。使用同仓库回调修复脚本生成的 U1 镜像，首次配置可通过 NEXUS_CASDOOR_CALLBACK_IMAGE 指定镜像 ID。已部署环境正常重启无需重新开通。

```bash
export AUTH_PLATFORM_SOURCE="$PWD/../LLM/auth-platform"
python3 deploy/sso/setup.py
mvn -B -q package
scripts/web-build
deploy/sso/build
touch .local/nexus-sso/enabled
python3 scripts/site_release.py install docker
( . scripts/env.sh && NEXUS_LIVE=1 NEXUS_PROVIDER=openai python3 scripts/process.py restart control )
python3 scripts/site_release.py publish native --verify
scripts/docker-openai roll-identity
deploy/sso/bind
( . scripts/env.sh && node nexus-console/casdoor-test.mjs )
```

首次执行 bind 会在两个工作区各创建一个新项目，每日预算上限 1 美元，不创建推理密钥，也不发起推理。脚本要求两个项目 ID 一致，冲突时停止。完成后重跑只补投影。日常备份须配对保管身份库卷与整个私有配置目录。不能将密钥、密码、Cookie 或配置文件提交仓库。需要恢复身份服务时使用 `docker compose -f deploy/sso/compose.yaml up -d`，保留卷和私有文件。故障时优先通过应急入口处理，移除启用标记会恢复旧的本地密码策略，须另行授权。

### 显式开通本机平台管理员

仅在双端完成上述绑定且获得授权后执行一次。普通 setup 和 bind 不会开通或恢复管理员。已完成开通的本机只需按需运行最后一条测试。加 `--write` 会在受控租户新建并删除临时角色，留下版本变化和审计记录。

```bash
python3 deploy/sso/setup.py --platform-admin
scripts/roll-native-control
scripts/docker-openai roll-identity
node tests/casdoor_admin.mjs
# 两个入口的换号、个人中心、设备日志、退出故障恢复与应急登录
( . scripts/env.sh && node nexus-console/casdoor-test.mjs )
```

本机控制面启动时从私有目录的 `platform.env` 加载 `NEXUS_AUTH_LOCAL_ADMIN`，精确匹配 Casdoor sub、中央主体、成员编号与首次代际。多个经批准的独立日常管理员用逗号分隔，每项格式为 `sub:principalId:membershipId:1`。每个标识必须是规范 UUID，主体、中央主体和成员各自必须唯一。先核对独立账号和中央成员、项目监控授权，确保没有普通企业绑定冲突，再更新私有配置并滚动更新双控制面。移除单个管理员时先停用对应中央成员，再移除对应条目并滚动更新。不按用户名、邮箱或组提权。普通企业绑定不能占用该主体。紧急撤权时先停用中央成员，后续请求会被拒绝。移走 `platform.env` 并滚动更新两端可移除本机映射，保留 `platform.ready` 防止重复开通。应急密码入口独立保留。

## 建议与边界

先让一个试点租户的只读成员通过 Casdoor 登录，仍由 Ai-Infra 控制项目授权。再接入 auth-platform 的治理接口，对比两边判定。差异解释清楚、撤权和故障演练通过后，按租户和动作启用中央授权。首个可独立交付的成果是统一登录。只需要统一登录时可以停在第二阶段。

本方案假设目标是控制台人类账号。推理 API Key、控制面内部服务令牌、推理请求计费与调度不接入交互登录。只在隔离实例实施试点，共享部署、用户、权限、密钥均不变。试点应用名 ai-infra、环境 isolated、首个动作 MONITOR 均为建议值。

## 现状和接入前提

| 已核对的事实 | 对方案的影响 |
|---|---|
| Ai-Infra 的 Enterprise.tsx 已使用授权码、PKCE、nonce，回调为控制台 origin 加根路径 /。src.tsx 用访问令牌换取 Nexus 会话 | 保留现有入口、回调和会话体验。不能照搬 auth-console 的 /callback |
| Enterprise.java 要求受众与客户端分离且校验 azp 或 client_id。平台登录手册描述的 Casdoor 受众为客户端 ID | 先验真实令牌。独立 Casdoor 校验配置，保留既有通用 OIDC 严格规则，禁止仅删除受众限制 |
| 本机公开发现接口返回 http://localhost:8000 和 S256。Ai-Infra 明文仅允许 127.0.0.1。历史治理候选端口 18090 本次连接失败，治理验收容器已退出 | 不能原样填入现有配置。隔离环境优先统一 HTTPS 地址，确保浏览器、容器、发现文档和令牌 issuer 一致。不可只替换主机名 |
| 平台治理验证器要求固定发行方、用途 tokenType=access-token 和实时 introspection。平台兼容性记录指出候选 v4.11.0 曾未拒绝不匹配的 redirect_uri | 先复核目标镜像与配置。未证明回调、用途和撤销负例通过前，保持隔离，不切换共享登录。历史结果不代表当前运行镜像 |
| 默认会话只存校验信息和身份元数据。治理 SDK 需要独立服务凭据和用户访问令牌 | SSO 阶段保持现有会话。隔离试点可开启加密保管和逐请求复核，不能把本地 login、sub 或 Nexus 会话当作上游令牌 |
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
4. 明确单点退出范围。通用 OIDC 试点只撤销本地会话，本机 Casdoor 的联动退出见文首。未开启复核时上游停用对已建立会话可能延迟至令牌过期，试点建议短令牌并演练紧急本地撤权。要求下次请求立即生效的租户需先完成实时校验。

### 二、中央判权

优先复用 WMS 已采用的治理服务及 CentralAccessClient，固定 SDK 源码版本和 CI 构建来源。服务端接入 /internal/governance/v1/context/resolve、/access/navigation、/access/scope-plan、/access/check-resource（后面三项同属 /internal/governance/v1）。使用服务 Bearer 和 X-User-Access-Token，边缘丢弃浏览器伪造的内部头。客户端不访问治理内部接口，不直连 SpiceDB。

隔离试点可显式开启会话复核。控制面在 PostgreSQL 的 console_session_proof 保管短期访问令牌及中央主体、成员和成员代际的 AES-256-GCM 密文。每次写入生成 12 字节随机 nonce，认证数据包含联合摘要、会话绑定值和密钥版本。绑定值覆盖工作区、主体、身份源配置和到期时间。V34 子表与会话同事务写入，以父表时间为准，到期立即拒绝，物理删除父记录时级联清理。不存刷新令牌。恢复备份后开放流量前清空恢复库会话。

每次使用企业会话先验证本地绑定，再在事务外调用 context/resolve，逐项核对中央身份。无凭据记录、密文被修改、成员停用或代际变化返回 401。缺少对应版本的密钥、治理服务不可达或请求超限返回 503。不会使用上次允许结果。Edge 预检与 Control 请求可能分别调用治理服务，容量评估需计入两次调用。

密钥由独立秘密管理系统注入。所有控制节点先配置旧、新两把密钥，确认都能读新版本后改为新、旧顺序。最后一个旧写入节点切换后至少等待 5 分钟，确认无未到期旧会话再移除旧版本。不要给不同密钥复用版本名。启停复核改变会话配置指纹，需重新登录。回退前撤销试点会话，统一切换所有节点，保留 V34 表。

| Ai-Infra 动作 | 拟定中央能力 | 资源及约束 |
|---|---|---|
| MONITOR | ai-infra.project.monitor | 指定项目，先覆盖运行只读及列表 |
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
| NEXUS_AUTH_SERVICE_TOKEN | 独立服务凭据，环境注入。服务标识 ai-infra-control，应用 ai-infra，环境 isolated。身份试点只绑定 context.resolve。范围验收另配置 access.check.callers、scope.check.callers 和 scope.owner.ai-infra=ai_infra_project |
| NEXUS_AUTH_SESSION_KEYS | 仅 auth-platform-pilot 使用。未设置时维持 P1，设置后格式为版本名:Base64密钥，最多两组以英文逗号分隔。版本名为 1–32 位字母、数字、下划线或短横线，密钥解码为 32 字节，首组写入。空值、重复版本或格式错误阻止启动 |

1. 浏览器只读 GET /admin/v1/sso。沿用现有 PKCE、state、nonce，回调路径为 /。首次 POST /admin/v1/session?bootstrap=true 使用用户 Bearer 及 X-Nexus 头。Edge 调 /admin/v1/identity 后原样转发，Control 独立认证。两个入口都不信任外部身份头。
2. Control 向治理服务 POST /internal/governance/v1/context/resolve。Content-Type 为 application/json，Authorization 为服务 Bearer，X-User-Access-Token 为原始用户访问令牌。请求体仅含 tenant_id。验证 HTTP 200、HUMAN、tenant_id、application_id、environment、caller_service_id、principal_id、membership_id 和正数 membership_generation。连接和请求设截止时间，限制并行，禁重定向。身份无效 401，治理故障 503，未绑定拒绝。中央成员拒绝在登录处按身份不通过处理，登录成功后的本地项目拒绝保持 403。
3. 身份以本地 enterprise_identity 的 issuer 和 sub 解析。沿用 FEDERATE 原子创建，不修改现有表。试点会话寿命取令牌剩余时长和 5 分钟较小值。每次请求按现有机制重查本地绑定及项目，旧会话不能续签。未配置密钥时中央停用在新 Bearer 校验时立即生效，已签会话最迟 5 分钟后失效。要求实时撤权的业务不能启用此阶段。
4. 关闭试点恢复原设置并重启所有控制面，撤销试点会话和本地试点成员，核对无密钥。回退不改共享身份源。没有全量登录切换、自动开户、管理员授予或密码迁移。

### P2–P5 开发拆分

| 交付单元 | 实现与数据契约 | 必须覆盖的失败路径 |
|---|---|---|
| P2a 会话凭据 | 新 Flyway 版本，按 SessionMapper 现有工作区和摘要联合键关联，一对一外键级联删除。列含密文、随机 nonce 和密钥版本，复用父表过期时间。采用 AES-GCM，关联数据绑定会话与主体，密钥不落库。创建和清理进入现有会话事务 | 回档、跨工作区、旧密钥轮换、篡改、并发退出、节点切换、密钥不可用 |
| P2b 注册和发布 | 平台侧登记服务、目录、中央组织成员、能力、项目资源和策略。映射唯一键为环境、应用、本地租户、项目。资源 ID 由服务端根据映射生成。发布版本和撤销状态可查询 | 重复发布、跨租户重名、过期成员、投影未完成、资源误删 |
| P3 只读对照 | Control 的项目权限入口、Api 中工作区相关直接判断、租户项目列表、监控页与导出建立逐项路由清单。requestId 关联本地动作、中央决定和耗时。按原因汇总差异，不记录主体为指标标签 | 本地拒绝中央允许、相反方向、空范围、超时、列表统计泄漏 |
| P4 强制只读 | 使用 CentralAccessClient.scopePlan 保留明确拒绝和依赖故障的区别，按租户、动作、资源类型及策略有效期验证响应。仅支持已实现的指定项目范围，未知规则拒绝。本人可见导航由 GET /admin/v1/tenancy 的 permissions 反映。切换单位为服务端租户加动作 | 客户端伪造项目、直接深链、旧会话、Basic 旁路、两节点配置不一致、断网及恢复 |
| P5 写操作 | 先 WORKSPACE，再 RELEASE，最后 KEYS。撤销事件以租户、授权版本和主体去重，重复执行不得重发密钥。对账确认网关已应用目标版本，异常期间冻结相关操作 | 并发撤权、提交后响应丢失、重复投影、网关落后、密钥越期 |

每阶段完成后核对 scripts/ci、隔离数据库与真实 HTTP 结果。真实浏览器验收需覆盖桌面和手机，退出后刷新不能恢复，失败提示可重试。正式域名、证书、组织、SDK 版本、密钥托管及生产发布独立审批。

## 核对依据

- 本仓库的 [登录组件](../nexus-console/Enterprise.tsx)、[控制面验证](../control/src/main/java/ai/nexus/Enterprise.java)、[会话实现](../control/src/main/java/ai/nexus/ConsoleSessions.java)、[租户契约](TENANCY.md)和 [项目校验](../control/src/main/java/ai/nexus/Api.java)。
- auth-platform ebda21e 的 docs/design/wms-auth-integration/CONTRACTS.md、auth-platform-governance/README.md、docs/implementation/oa-auth/phase-1/CASDOOR_COMPATIBILITY_UPGRADE.md、GovernanceContextController、InternalContextService 和 CentralAccessClient。

## 隔离验收操作手册

需要 JDK 21、Maven、Docker、Go 1.25.8 或兼容版本、curl、patch、shasum、Python 3、Chrome、控制台锁定依赖和包含 initdb、postgres 和可从 PATH 调用的 psql 的本机 PostgreSQL 发行目录。两个仓库分别检出上述基线或本次实现提交。请从 Ai-Infra 根目录运行，先把 AUTH_PLATFORM_SOURCE 指向本机受信任的 auth-platform 检出目录。脚本将直接执行该检出的治理工具。

```bash
export AUTH_PLATFORM_SOURCE=/path/to/auth-platform
export NEXUS_TEST_PG_BIN=/path/to/postgresql/bin
(cd "$AUTH_PLATFORM_SOURCE" && mvn -B -pl auth-platform-server,auth-platform-sdk -am -DskipTests clean package)
scripts/ci
NEXUS_CASDOOR_CALLBACK_IMAGE=$("$AUTH_PLATFORM_SOURCE/deploy/casdoor/build-callback-image.sh") || exit 1
export NEXUS_CASDOOR_CALLBACK_IMAGE
scripts/verify-auth-platform --scope
scripts/verify-auth-platform --observe-smoke
# 另起独立的 24 小时窗口，运行期间保留回环端口
scripts/verify-auth-platform --observe
```

- 治理数据库和图服务随机分配回环端口。回环端口 18090、18091、19258 和 19259 需空闲。网络默认使用 10.227.213.0/28，冲突时用 NEXUS_PILOT_SUBNET 指定本机未使用的私有网段。脚本不会启动或复用共享治理管理台。
- 平台 CLI 创建独立主体及成员，测试在新的临时 Ai-Infra 库创建 lab 项目。只有显式绑定后才允许试点登录。依次验证应用、用途、只读授权、会话上限、浏览器登录、刷新、跨项目、撤权、中央停用、治理故障和本地登录。
- 脚本成功仅代表隔离试点通过。独立登录升级验收仍按 auth-platform 的 CASDOOR_COMPATIBILITY_UPGRADE.md 执行，不能用 tokens 阶段代替完整 code-flow 结果。
- 验收退出停止本次资源。若进程意外中断，先核对运行目录、容器及网络标签。临时目录含私密测试资料，不可上传、打包或加入 Git。

## 原始镜像的历史结果与修复候选

2026-12-16 在独立 PostgreSQL 和 Casdoor v4.11.0 上执行平台的 code-flow 验收。镜像摘要为 sha256:138b5e46d49ad678ea2d53487fa74f8aae6e3ee3a670fc1b62ebe981c2a9d964。JWT-Custom 实测 aud 仅含本应用，azp 同客户端，owner 和 sub 与隔离目录一致，tokenType 区分 access-token 和 id-token。

| 平台验收项 | 结果 |
|---|---|
| 错误 PKCE verifier | 拒绝，通过 |
| 重复兑换已使用授权码 | 拒绝，通过 |
| 兑换时回调地址不一致 | 未拒绝，阻止共享切换 |

2026-12-20 由 auth-platform e71b86a 提供固定源码、校验摘要和服务端补丁。授权码记录原始回调地址，兑换前要求完整一致。补丁生成的本地 arm64 镜像 ID 为 sha256:81d7e827515d072bf65173cca44584efb19b7dbe00781d9edf8e0b6447064601。已校验运行中 commitId 与补丁摘要一致。三个独立负例均返回 invalid_grant。真实 Chrome 登录、刷新、退出、双节点会话和中央停用通过。上游基线版本号相同，不能仅按版本号判定已修复。

设置 NEXUS_CASDOOR_CALLBACK_IMAGE 时跑完整 code-flow。未设置时保留原镜像和 tokens 兼容回归，不运行 P4 验收。新建隔离库会增加 CodeRedirectURI 文本列，旧授权码须重新登录。尚未迁移共享库或验证全部既有应用。正式替换前按平台 CASDOOR_COMPATIBILITY_UPGRADE.md 继续 U2–U5，保留旧库备份和恢复路径。

## 中央试点的前置代码改动

第 1 项已在 auth-platform 3b1151b 实现。第 2 项已通过临时目录和授权图验证。第 3–4 项的 MONITOR 对照已接入隔离控制面。第 5 项已在独立节点验证双重检查，默认部署仍按本地授权。

1. 在 auth-platform-protocol 的 ScopeDtos 增加 AI_INFRA_PROJECT_RESOURCE_TYPE，值为 ai_infra_project。ScopeResourceBindings.supports 显式登记，allows 只接受 SPECIFIED_RESOURCES，validFacts 拒绝门店、仓库或部门归属字段。ScopeResourceBindingsTest 遍历 Kind 验证全租户和未知类型均拒绝。同步验证服务端 Owner 白名单、目录发布、授权图投影和 SDK 序列化。
2. 固定 app 为 ai-infra、环境为目标分区，中央 tenant UUID 由服务配置选择。资源键为本地租户代码、冒号和项目数字 ID，例如 lab:3。项目租户从 project 表取值。应用、环境和中央租户参与分区。同名不同租户不可互通。资源删除后禁止旧键重用。
3. 在 Control 增加请求级判定组件，构造 CentralAccessDtos.Check(tenantId, expectedMembershipGeneration, requestId, capability, resourceType)，对照使用 CentralAccessClient.scopePlan 区分明确拒绝和调用失败，强制阶段同样使用 scopePlan 并取交集。主体用验证后的成员代际，requestId 每次独立生成。仅接受 SDK 验证后的当前版本和有效范围。不同授权之间取并集，同条授权的条件取交集，再与本地项目集合取交集。未知条件、缺漏字段和过期决定均拒绝。
4. MONITOR 首批覆盖 InsightsApi 的 GET /admin/v1/projects/{p}/overview、OpsApi 的 GET /admin/v1/projects/{p}/ops/live。本人入口同步覆盖 GET /admin/v1/tenancy 和会话 bootstrap。Workspace 的 pulse 与项目详情仍单独要求 WORKSPACE。原先隐含 MONITOR 的角色若两边动作不一致，先消除差异再切换。
5. 每个租户和动作按 local → shadow → 双重校验 → 中央授权 切换，版本变更需记录操作者、旧值、新值、目录版本与时间。验证条件包括同一成员在项目 A 允许而 B 拒绝、跨租户同号项目拒绝、项目新增默认拒绝、全量拒绝时列表为空、撤权后旧会话下次读取即失败。灰度中任何未解释的权限扩大都停止推进。

### P1 隔离试点验收记录

- 真实平台 CLI 初始化独立组织、成员及服务，context/resolve 返回对应中央成员。未绑定主体、错误应用和 ID Token 被拒绝。绑定后仅可查看指定项目，跨项目访问与签发密钥均被拒绝。
- Chrome 通过 Edge 完成 Casdoor 授权码和 PKCE 登录，桌面显示运行只读，390 像素宽刷新恢复。撤销本地授权后原会话不能访问项目。中央停用后原 Bearer 被拒绝。停止治理服务后新 Bearer 校验返回 503，本地管理员仍可登录。通用 Keycloak 同样完成浏览器回归。
- 冷启动和高负载复跑出现过中央依赖不可用与 503，另有一次浏览器等待超时。隔离脚本增加真实成员就绪验证，治理侧只在测试环境将读取期限设为 2500 毫秒，限定测试 JVM 处理器数量并优先回环 IPv4。新环境从创建到自动清理完整通过。未确认间歇性异常根因，未证明高并发、双节点或长时间稳定性。
- 上述验证不覆盖生产登录、实时中央撤销已签会话、中央项目授权或存量账号迁移。未通过的回调检查仍阻止共享切换。

### P2 与 P3 首轮隔离对照记录

- 固定 auth-platform 3b1151b。SDK 与服务端来自同一次干净构建。旧服务包可能仍嵌入不支持 ai_infra_project 的协议，启动时会拒绝 Owner 配置。遇到此情况检查构建来源，禁止放宽资源白名单。
- scripts/verify-auth-platform 不带参数验证会话复核和浏览器闭环。加 --scope 后另起一次性内存 SpiceDB，加载平台 P3 schema，用 tests/ProjectScopeProbe.java 在专用库发布 ai-infra.project.monitor，创建只读角色与单项目授权，等待目录和策略投影就绪。仅测试进程使用平台治理运行时，Control 通过 SDK 访问服务，不直连授权图或治理库。
- 两个 Control 进程共用独立 PostgreSQL。旧会话可跨节点读取，新写入使用新版本，旧节点缺少版本返回 503，另一节点仍可使用该会话。改变密文后拒绝访问。中央停用后原 Bearer 和会话均返回 401。断开治理服务后均返回 503，本地管理员仍可用。清除父会话后凭据记录为零。
- 真实 SDK 的 requireScope 返回唯一指定项目，checkResource 对该项目允许，对异租户同号和未指定编号拒绝。中央撤权并完成投影后原令牌判定拒绝。本地 overview 仍允许，证明对照没有改写本地角色。中央成员停用与单个项目撤权是两种独立操作。
- 验收中一次临时数据库准备失败，增加数据库可查询检查。部署前仍需进行备份恢复、并发撤销、长时间稳定性和容量验证。中央故障时需要认证的企业退出请求也可能失败，可由本地管理员撤销会话。原始镜像的回调检查仅在新补丁候选上通过。

## P3 控制面逐请求对照

普通构建保留本地授权。隔离试点通过 ServiceLoader 加载 MonitorScope 实现。先按上面的手册从指定提交干净构建平台及本仓库。运行 scripts/verify-auth-platform --scope 会在临时目录生成试点包、准备授权并核对差异。独立构建可运行以下命令，目标文件须不存在。

```bash
scripts/build-monitor-pilot .local/monitor-pilot.jar
```

脚本检查平台 HEAD 和 SDK、协议目录的受跟踪变更，复用该工作区的构建产物，不能验证外来 jar 来源。使用可信检出，勿复用其他提交的 target。额外打包协议、SDK 类及适配器，不携带治理服务或自动配置清单。普通控制面包无提供方。除 P1 环境和 P2 密钥外，试点包还需设置 NEXUS_AUTH_MONITOR_SHADOW 为单个本地租户代码，如 lab。缺少提供方、非隔离模式、未开启复核或租户代码非法时拒绝启动。撤掉变量并重启全部节点即可停用对照，保留中央会话复核。

| 路由（前缀 /admin/v1） | 本地数据与对照单位 |
|---|---|
| POST /session?bootstrap=true | 在首次登录检查前比较指定租户下所有可监控项目 |
| GET /tenancy | 每次列表请求取一次范围，对比完整项目集合，包含中央独有的项目 |
| GET /projects/{p}/overview | 从项目归属查询取得租户，在返回概览或 403 前比较单个项目 |
| GET /projects/{p}/ops/live | 与概览使用相同授权入口，覆盖高频轮询 |

只处理通过中央复核的会话和已验证的企业 Bearer。普通本地身份、其他租户详情、无有效项目归属的详情跳过。列表仅比较目标租户。项目工作区、心跳、费用及密钥操作保留原权限。服务端取成员代际，生成独立请求编号，SDK 校验计划有效期与版本，适配器再核对主体、成员和调用服务，仅接受指定项目。对照不会改变返回列表、HTTP 状态或本地角色。

每个节点最多同时发起两次范围查询，连接期限 300 毫秒，请求期限 1500 毫秒。同步执行会增加响应时间，单独测量该段耗时。无排队、重试和跨请求缓存。身份复核失败仍按 P2 拒绝。范围查询失败只记录 unavailable，并发已满记录 busy。两者都不计入一致率。

用日志 monitor-shadow 关联请求编号、决定编号、策略及目录代际、本地与中央集合大小、交集大小和耗时。指标 nexus.auth.monitor.shadow 的标签为 mode、route 和 result。match 表示集合完全相同，local_only 表示仅本地多出项目，central_only 表示仅中央多出项目，mixed 表示双方各有独有项目。排查时先按入口和决定编号核对成员代际、项目映射、授权生效区间和投影版本，保留本地授权。

下一阶段在隔离环境连续观察至少 24 小时，统计各入口一致率、两种服务故障占比和额外延迟。排除演练窗口后，未解释的差异应为零。任何权限扩大、故障或延迟超出约定预算均暂停推进。共享切换还需验证目标环境运行的实际镜像和历史数据。

### 2026-12-20 隔离验收

| 条件 | 已核对的控制面行为 |
|---|---|
| 目录尚未发布 | 对照记录 unavailable，本地已授权概览正常返回 |
| 中央和本地均允许 | 四个入口记录 match，登录和列表均使用实际项目 |
| 临时推迟本地授权，保留中央授权 | 四个入口均记录 central_only，列表为空，其余三个入口返回 403 |
| 恢复本地授权后撤销中央项目授权 | 记录 local_only，旧会话仍可读取本地已授权概览，列表内容与撤权前相同 |
| 中央停用成员或治理服务中断 | 会话和 Bearer 分别按 401、503 拒绝，本地管理员可独立登录 |

scripts/test-monitor-shadow 额外使用阻塞客户端验证双并发上限、无等待跳过、异常恢复、租户过滤及双方各有差异的场景。此项加入通用 CI。真实 SDK 联调由独立验收脚本完成。短时回归不能作为持续观察的结果。

## P4 单租户 MONITOR 双重授权

仅隔离试点使用。为专用控制面包配置 NEXUS_AUTH_MONITOR_ENFORCE=lab，并取消 NEXUS_AUTH_MONITOR_SHADOW。两项同时配置、租户代码非法、缺少会话复核密钥或未加载 SDK 均阻止启动。两个开关都未设置时维持现状。切换前对所有目标节点核对同一镜像、密钥版本、模式与租户，禁止将不同模式节点放入同一流量池。隔离脚本使用独立端口逐个直连，未实现跨节点配置自动协调。

| 场景 | 强制节点行为 |
|---|---|
| 本地和中央均允许同一个项目 | 允许读取，列表保留 MONITOR |
| 中央授予而本地无权 | 不新增项目或动作，详情拒绝 |
| 撤销中央授权，原本地授权仍有效 | 原会话详情和 Bearer 直链均返回 403，列表移除只读项目，无可用项目时登录首屏返回 403 |
| 角色还有其他权限 | 仅移除 MONITOR，保留其余动作。项目由数据库反查租户，其他租户沿用本地规则 |
| 本地 Basic 或由其派生的会话 | 没有中央成员证明，试点监控拒绝。管理员仍保留独立管理权限 |
| 目录未就绪、SDK 校验失败、并发达到上限 | 需要中央判定时返回 503，无缓存或本地放行。对照模式只记异常 |

回退会恢复原本地 MONITOR 授权。先检查仅本地允许的差异，按需撤销本地授权，再停流、移除强制变量、统一切到对照或本地、复核后恢复流量。不得通过自动回退解除中央撤权。BILLING 和写操作继续沿用原有规则。

## 持续对照与退出

### 2026-12-21 观察故障与复验方案

12 月 20 日 10:45 启动的隔离观察完成 704 轮，2816 次决定一致。22:29 第 705 轮首屏返回 `unavailable`，耗时 1,518,121 微秒，同轮其余三个入口一致。SDK 请求预算为 1500 毫秒，耗时与超时相符，现有证据无法确定具体故障点。该轮未完成全天撤权验收。

1. 区分中央调用不可用、并发已满、请求失败和权限差异。只输出预定入口、结果类别、序号和耗时，避免记录身份或异常正文。异常轮不计入通过轮次及 P95。
2. 隔离依赖容器关闭日志驱动，控制面仅在测试时读取临时输出。退出时删除文本日志及凭据。检查旧窗口已停止、端口空闲、专属资源已回收后再启动。
3. 先跑隔离短测，在同一身份下检查真实撤权及资源清理。随后重新启动独立的 24 小时窗口。禁止把中断前的数据拼接到新窗口，禁止放宽超时、重试失败样本或更改线上权限。

在仓库根目录使用 `scripts/nexus observation` 查看最近写入的全天窗口。新版按 `monitor-duration` 区分短测和全天窗口。旧版有撤权证明时按证明中的时长筛选，缺少时长信息时可指定目录复查。可选参数为指定的 `.local/iam-*` 目录和 `--json`。只有显式指定 `--smoke` 才按短测规则检查。该命令只读取采样和结果，不发起登录或启动另一份验收。

- 退出码 2 表示正在采样或等待收尾。逐轮校验序号、时间偏差、四个入口的匹配结果和有效耗时。判权 P95、P99 和最大值只统计完整匹配的轮次，单位为微秒。另看 stage_p95_us 和 stage_samples 区分业务请求全程与续期，旧数据缺少的计时不补零。
- 退出码 1 表示缺样、请求或决定失败、输入不完整或缺少收尾证明。`unavailable` 表示中央调用不可用，`busy` 表示并发已满，`request_failed` 表示请求或响应校验失败，`mismatch` 表示入口缺失、重复或授权决定不同。`failed_round` 从 1 开始，原始 `index` 从 0 开始。旧版已启动的窗口不会自动生成新结果文件，仍需按原流程核验撤权、退出状态和资源回收。
- 新版在确认撤权后的概览仅本地允许时暂存结果。验收进程正常退出且专属资源完成回收后，才将其发布为同目录的 `monitor-result.json`。退出码 0 还要求轮数、末轮时间和目录全部对应，短测不计入全天验收。普通测试仅写临时目录，独立试点在清理时删除本轮文本日志，保留脱敏采样及结果。

--observe 只在独立回环试点执行，不给业务用户授权。持续使用同一控制面、治理服务、授权图和临时数据库。授予测试成员单个项目的短期只读权限，覆盖 24 小时窗口并预留半小时。每半小时用同一隔离身份重新登录，每分钟创建新的短会话并检查首屏、列表、概览、实时监控。预期 1441 轮共 5764 个决定。脚本在缺样超过 30 秒、决定缺失、服务失败或差异时停止。结束后撤销授权并验证仅本地允许，再清理临时资源。--observe-smoke 使用两轮短采样验证同一路径。

Casdoor 容器就绪后，观察脚本按调度锁、栈锁的顺序为治理服务和控制面预检取得独占权，最多等待 900 秒。持锁时定时评测顺延，手动评测返回 75。全天窗口在授权就绪后、启动采样钟之前放锁，短测持锁至验收退出。此措施只隔离启动阶段，全天窗口仍可能与其他工作负载重叠。

观察模式使用两个相互独立的本机临时 PostgreSQL 实例，分别供治理服务和 Ai-Infra 使用。治理 CLI、探针和服务使用同一个随机命名的治理库和受限角色，避免每条 SQL 都经 Docker Desktop 转发。Casdoor 继续使用容器内的专用 PostgreSQL，Casdoor、数据库容器和 SpiceDB 的 CPU 相对权重均为 2048。普通联调仍用原来的容器治理库。体现在耗时上的差异需结合主机负载看待。

预检执行全部客户端的兼容性检查。采样时仅对业务成员执行一次带 PKCE 的授权码登录与兑换，检查 nonce 和令牌用途分离，不重复创建夹具或写令牌文件。身份与权限仍由服务逐请求复核。续期失败即终止。失败时检查 diagnostic.auth_failures 中 context 或 scope 开头的相邻采样计数增量。没有两份可用快照时不推断具体原因。

运行目录的 monitor.jsonl 记录采样时间、入口、结果和 SDK 耗时（微秒）。不能只看行数，需核对最终 PASS MONITOR observation and revoke 86400 seconds、退出状态与资源回收。窗口内禁止重启 Docker、复用本机验收端口或同时启动另一份验收脚本。提前退出时先核对 observe.pid 与实际进程归属，向本次 Python 验收进程发送 TERM 触发回收。未经核对不要按旧 PID 停止进程。此验证使用合成身份和固定低频采样，不能替代生产容量或存量迁移验证。

### 故障定位与兼容

身份上下文与项目范围共用指标 `nexus_auth_failures_total`。stage 区分 context、scope，reason 仅允许 connection、timeout、response、dependency、capacity 和 interrupted。未获得明确原因时记为 dependency。故障仍拒绝访问，撤权仍依照原身份与权限处理。旧观察没有原因字段，不能凭时间回填故障类型。

固定版本的 SDK 在脱敏时丢弃了底层异常。scripts/build-monitor-pilot 只在临时目录对固定 Git 提交的客户端源码应用 control/src/shadow/scope-diagnostics.patch。补丁给原有 503 异常附加不可回溯到请求的类别码，不保留原因对象，不更改认证、校验、响应预算、重试和取消规则。原始平台仓库和产物保持不变。升级上游时优先移除本地补丁并使用上游提供的原因码。构建后执行 `python3 tests/scope_diagnostics.py`，使用随机回环端口测试实际 SDK 客户端，无需访问正在运行的验收窗口。
