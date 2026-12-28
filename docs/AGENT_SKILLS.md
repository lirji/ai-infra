# 企业技能使用与验收

11 个项目技能都在 [.agents/skills](../.agents/skills) 中。每个目录有操作说明、独立输入样例和启动提示。可以在支持项目技能的客户端中显式使用 `$document-fidelity` 等名称，也可以直接运行 CLI 或注册本地 MCP。无需模型、GPU、数据库账号或 API Key。

## 首次使用

在项目根目录使用 Python 3.12 创建独立环境。安装阶段需要访问包源，运行时只处理本次输入。

```bash
python3 -m venv .local/skill-tools
.local/skill-tools/bin/python -m pip install --require-hashes -r scripts/skills/requirements.txt
scripts/agent-skills list
scripts/agent-skills schema procurement-match
scripts/agent-skills run procurement-match < .agents/skills/procurement-match/references/example.json
.local/skill-tools/bin/python -B tests/agent_skills.py
```

演示的三单核对用两笔收货匹配一笔发票。两个余额都是 0。其他样例有意包含异常。CLI 输入为单个 UTF-8 JSON 对象，上限 2 MiB，拒绝重复键和未知字段。字段类型和条数以对应 schema 为准。金额采用非负十进制字符串，最多 9 位小数。每批单一租户、单一业务口径，权限测试使用脱敏的跨租户用例。

| 退出码 | status | 如何处理 |
| --- | --- | --- |
| 0 | pass | 这批观测满足规则，确认样本和授权覆盖率后再下结论 |
| 1 | review | 查看 metrics、findingCount 及 findings。按一基序号回到输入记录。最多显示 100 条明细，truncated 为真时保留全部关联记录缩小复核范围 |
| 2 | invalid | 输入或关系不合法。校验错误 path 中的数组下标从 0 开始。修正后重跑，不要把拒绝解析当成业务结论 |

## 可用技能

| 技能及操作手册 | 核验单位 | 关键依据和限制 |
| --- | --- | --- |
| [rag-evidence-evaluation](../.agents/skills/rag-evidence-evaluation/SKILL.md) | 每条主张与有序命中 | 沿用 [证据排名](../scripts/retrieval_evidence.py)。每条提供授权集合、独立金标、实际引用序号。越权时该条召回计零。未引用单列，不能证明答案语义正确 |
| [document-fidelity](../.agents/skills/document-fidelity/SKILL.md) | 原件块、解析块、边界样本 | 对比金额、否定词、原文、顺序和关联上下文。参见[切片调查](CHUNKING_AUDIT.md) |
| [trace-diagnosis](../.agents/skills/trace-diagnosis/SKILL.md) | 单条同步树 | 计算子调用区间并集，同一等待只扣一次。拒绝多根、环、缺失父节点和超出父区间 |
| [knowledge-permission-audit](../.agents/skills/knowledge-permission-audit/SKILL.md) | 主体、租户、资源、动作 | 检查 v1 授权对象重名、误拒、误放行和撤权残留。verifiedRevocations 只统计撤权前确实可访问且撤权后不可访问的配对 |
| [capacity-benchmark](../.agents/skills/capacity-benchmark/SKILL.md) | 每轮并发 | 最近秩 P95、P99、成功吞吐、失败、样本不足、同档基线回退。仅在已测档位上计算连续通过上限 |
| [policy-conflict](../.agents/skills/policy-conflict/SKILL.md) | 统一主题和适用范围 | 对照有效期闭区间内的标准化结论。先拆例外和适用人群，再由制度负责人判断优先级 |
| [procurement-match](../.agents/skills/procurement-match/SKILL.md) | 采购行和关联单据行 | 累计验收和开票，重复行只计一次且报错。未税金额逐行比较，未收货或未开票可能仍在途 |
| [bid-response](../.agents/skills/bid-response/SKILL.md) | 条款与验收点 | 按响应证据的文档和页码回查。冲突、缺项、偏离与部分响应均需复核 |
| [quality-trace](../.agents/skills/quality-trace/SKILL.md) | 批次有向图 | 追溯上游和受影响下游，区分已出货和未验收的处理措施。共享祖先不表示所有分支都受影响 |
| [knowledge-gaps](../.agents/skills/knowledge-gaps/SKILL.md) | 去重工单和已归类主题 | 依缺证据、未解决、升级和严重度排序，排除权限或服务失败后决定是否补文档 |
| [ai-task-cost](../.agents/skills/ai-task-cost/SKILL.md) | 任务与唯一调用费用 | 全部成本除以解决数，重试和未解决费用可能重叠。要求每个任务有费用依据，无解决时分母为零，结果为空 |

## 知识权限升级前核对

`knowledge-permission-audit` 支持原来的 `probes`，也可单独传入 `v1Resources`，或同时传入两者。独立登记保留资源类型、租户和局部编号，不含令牌、正文、客户端地址或凭据。仅在受控本地环境核对。脱敏后须保留原有分隔符边界和相等关系。交叉核对时，`ownerTenant` 和 `document` 必须能定位同一份登记中的文档。

```bash
scripts/agent-skills run knowledge-permission-audit < .agents/skills/knowledge-permission-audit/references/v1-resources.json
```

样例故意包含两种不同拆分，返回 1。`invalidTenantPrefixes` 统计含下划线、首尾 Unicode 空白或 ISO 控制字符的租户记录数，`invalidDepartmentIds` 统计含首尾 Unicode 空白或 ISO 控制字符的部门编号数。部门、文档编号中的下划线可保留。`ambiguousResourceKeys` 统计同一类型中由多个对象共用的历史键数。报告只给出一基序号。每批最多 2,000 个资源和 2,000 条观测，仍受总输入大小限制。按资源类型与完整历史拼接键分组后分批，同组不能拆开。只交清单时 `probes=0`，访问控制仍未验证。发现歧义先隔离所有涉及的读写路径，再由权限负责人逐件确认。工具没有修改或删除权限的能力。

若输入包含孤立的 UTF-16 代理码元，校验器将拒绝整批输入并返回 2。有效代理对表示的扩展汉字可正常保留。检查历史部门时使用独立原始登记，脱敏保留空白及控制字符的位置。旧任务已修剪的部门值不能单独证明原归属，须由负责人比对来源、未完成任务和现在的部门授权。核对结果不代表在线组织目录或后台作业已重新鉴权。

## 本地 MCP

在客户端配置中使用绝对路径，下面只启用两个工具。启动时必须列出允许的技能，不支持运行中扩权。停止进程即可关闭，不监听网络端口。

```json
{
  "mcpServers": {
    "ai-infra-review": {
      "command": "/absolute/path/to/Ai-Infra/scripts/agent-skills",
      "args": ["serve", "document-fidelity", "rag-evidence-evaluation"]
    }
  }
}
```

工具使用与 CLI 相同的 JSON 对象。读取 structuredContent.status 判定业务结论，review 是有效结果，invalid 会设置 isError。工具白名单限制当前进程可调用的函数。调用方仍负责身份、租户筛选、输入真实性和客户端会话留存。报告包含业务数值与序号，按原始数据权限保护。不要把凭据或原始日志发给模型。使用独立的受信任本地客户端，MCP 的 2 MiB 检查发生在 SDK 解码以后。

## 获取工程观测

单条 Jaeger 查询导出可在本机直接分析，保留输入 spans 顺序用于定位。命令只读时间、引用、错误和 HTTP 状态。示例预算为 500 毫秒。

```bash
scripts/agent-skills jaeger --budget-us 500000 < trace.json
```

在已具备项目测试镜像、编译产物和 Docker 的隔离机器上执行容量复核。保留原命令退出码，后续技能只核对 500 并发数据。其他档位、权限和节点退出后的检查仍以完整压测日志为准。

```bash
python3 -B tests/edge_capacity.py --check-slo --skill-samples > .local/edge-slo.log
sed -n 's/^skill-samples //p' .local/edge-slo.log | scripts/agent-skills run capacity-benchmark
```

业务输入取自经授权的脱敏导出。工具没有接入 ERP、工单系统、IAM 或供应商账单后台，不发起审批、支付、投标、召回或写库。由业务负责人确认规则、单位和数据完整性，再用真实留出样本验收。
