# Chunking v9 第八批逐句回执与严格摘录复验

2026-12-28。接续[模板与任务绑定](chunking-v9-templates.md)。平台实现见[知识服务和协议](https://github.com/lirji/langchain4j-platform/commit/94c081b)、[会话端严格摘录](https://github.com/lirji/langchain4j-platform/commit/9c8f681)和[代次往返](https://github.com/lirji/langchain4j-platform/commit/aa703e3)，最终断言见[复核阶段的失效码](https://github.com/lirji/langchain4j-platform/commit/b53fa25)。[独立核对脚本](https://github.com/lirji/ai-infra/blob/1c35bde/tests/chunking_v9_stream.py)使用同一组合成原文。

## 能力与限制

本批实现受控的知识查询和会话端组件。尚未注册公开路由，生产仍走 v8。严格摘录只接受模型选择的原文条目序列。改写、总结、跨文档推理和按语义判断答案仍需单独评测。

1. VerifiedEvidenceQuery 只接收受信排序后的命中及读视图。身份来自 TenantContext。只接受 KnowledgeAuthz 的 ENFORCE 模式。SHADOW、缺失身份、错误分区、旧投影和撤销授权均阻止返回。输入最多 128 个命中，每次最多读 32 个归档对象、2 MiB，读缓存限定在一次查询内。单组最多 64 个条目、8192 个 UTF-16 单元。整次最多 128 个条目、16384 个 UTF-16 单元。超出展示额度时舍弃整组。
2. 非空结果创建独立 Redis 回执。每个租户和用户组合最多 32 份，单条最多 32 KiB，有效期 180 秒，读取不续期。目录保存身份摘要、读视图、组摘要和投影标识。回执不含可复用的授权结论。Redis 键使用随机回执的摘要，导出样例只含占位符。
3. SentenceEvidence 组摘要覆盖组号、文档、版本、原文与物理范围。复核请求只传回执及选中组摘要。知识服务重新检查主体、部门、权限范围、当前版本、删除状态、读视图和文档读权。调用方不能用回执换取原文。
4. VerifiedCitationStream 在本轮生成随机短号。模型只接收编号和转义后的原文，必须逐组按顺序选全条目。例中只选择“七天内可退。”而漏掉“定制品除外。”会整次失败。缺号、重复组、跨轮编号、附加自由文本、伪造编号及启用脱敏时会发生变化的摘录均拒绝。输入预算由调用方提供，并额外限制上下文字符和 UTF-8 字节。选择结果最多缓冲 65,536 字符。
5. 发给模型前、正文前、citations 事件前和 done 前分别复核所有进入提示的组，包含未引用组。正文前失效只发错误。正文后失效会阻断后续事件，无法收回已经发出的字节。断连停止发送。对外引用仅带本轮短号、文档、版本和物理范围。

## 隔离演练

使用模拟身份、模拟权限判定和真实 Redis、MinIO。G1 上的原件以新投影身份归档到 G2，在回执复核期间切换。随后回到相同内容、相同文档版本的 G1。纪元从 9 升到 10 再到 11，前两次的回执均不可用。另检验同代停读恢复、删除、回执过期、主体变更、额度和错误摘要。

上述往返只涵盖[迁移手册](../chunking-v9/MIGRATION.md)中 F09 的部分读路径。用例在测试目录里构造单文档封存凭据，未连接真实向量、全文或图索引，也未执行生产切换。

## 复验命令

从 Ai-Infra 根目录执行。需要相邻平台仓库、JDK 21、Maven、Docker 及本机 Redis 和 MinIO 镜像。

```bash
set -eu
platform=../LLM/langchain4j-platform
out="$platform/knowledge-service/target"
(cd "$platform" && bash deploy/test-chunking-v9.sh --with-objects)
python3 -B tests/chunking_v9_stream.py "$out/v9-stream.json"
(cd "$platform" && mvn -B -pl knowledge-service,conversation-service -am test)
bash scripts/ci
```

专项脚本以合成规则和例外句从实际归档生成 JSON，替换回执后交给会话服务反序列化。会话测试使用可控选择器、复核回调和 SSE 事件收集器。两服务尚未通过 HTTP 调用。Ai-Infra 使用独立实现的字段编码重算组摘要，检查八种错误。仅执行 scripts/ci 时使用固定样例。

### 实测结果

在提交 b53fa25 的隔离快照运行。知识服务专项 109 项，会话端 4 项，均通过且无跳过。七组跨库导出核对通过。知识服务、会话服务及依赖模块全量 1149 项，跳过 35 项，零失败、零错误。专项和全量存在重叠。Ai-Infra 的 scripts/ci 通过。

原目录首次全量回归出现四项解析异常，其中一项缺失 PdfWordLayout 类。现场编译输出在测试期间变化。隔离快照完整重跑后四项均通过，未修改解析器，也未确认原目录重编译的触发者。

## 下一步

- 接入经过服务身份认证的内部复核客户端与服务端，保留原主体上下文和请求截止时间。继续验证真实 IAM 撤权、依赖不可用和读权限隔离。
- 将 v9 检索命中、模型选择器和严格摘录接入正式路径。验证历史、影子请求和断开连接时的上游取消。普通自由回答尚不能取得逐句保证。
- 继续迁移手册中的增量缺号、异步租约、墓碑、回切窗口、写入后崩溃和跨库恢复演练。
