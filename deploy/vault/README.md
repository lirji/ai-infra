# 本机隔离 Vault

[English home](../../README.md) · [中文首页](../../README_CN.md) · [部署与恢复](../../docs/README.md#部署与恢复)

显式运行 scripts/docker-openai vault 才会启用。首次使用终端提供的 OPENAI_API_KEY，以只允许首次写入的方式导入 KV v2。后续遇到 .local/use-vault 标记时使用本地 Vault 并拒绝与外部 Agent 混用。原生工作区的凭据来源独立。

容器使用 none 网络，只在自身回环监听，未发布端口。读写通过本机 Docker 标准输入进行。初始化后撤销初始根令牌。运行时 AppRole 只读 nexus/data/openai，每次登录获取一次性令牌。宿主机会话每 20 秒核对一次变化，网关仅挂载内存卷。核对失败时尝试移除内存副本，不回退环境密钥。测试命令 scripts/docker-openai verify 不会发送推理。

保留 nexus-vault_vault 加密数据卷和用户私有目录 ~/.local/share/nexusai-vault。目录内 unseal 为单份解封材料，runtime.json 为只读 AppRole 登录材料，仅限当前账号访问。同机保存便于本地恢复，不能防御宿主账号或 Docker 管理员失陷。不要将它们提交、分享或随测试容器清理。生产环境需分离密钥托管和管理权限。

Docker 重启后执行 scripts/docker-openai up 重新解封并恢复会话。切换到已授权的新供应商密钥须由有写入权的维护者更新 Vault，启动脚本不会覆盖已有值。更新 KV 后可执行 scripts/docker-openai vault 立即同步。没有自动向 OpenAI 申请或吊销密钥。
