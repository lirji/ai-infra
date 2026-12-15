import beforeTrial from "./extraction-before.json";
import afterTrial from "./extraction-canary.json";
import { useEffect, useState } from "react";
import { App, Button, Input, Popconfirm, Tag } from "antd";
type Row = Record<string, any>;
type Send = (target: string, body: Row) => Promise<boolean>;
function Allocation({ g, send, busy }: { g: Row; send: Send; busy: boolean }) {
  const rows: Row[] = JSON.parse(g.entries);
  const [values, set] = useState<Row>({}),
    [note, write] = useState("");
  const items = rows.map((r) => ({ id: r.id, usd: values[r.id] || "" }));
  const ok =
    items.every(
      (x, i) => /^\d+(\.\d{1,9})?$/.test(x.usd) && +x.usd <= +rows[i].cap,
    ) && Math.abs(items.reduce((a, x) => a + +x.usd, 0) - g.residual) < 1e-10;
  return (
    <details>
      <summary>
        {g.billed} · {g.model} · {rows.length} 笔 · 待分摊 ${g.residual}
      </summary>
      <p>逐笔录入供应商凭据对应金额（美元）。合计与上限由服务端再次校验。</p>
      {rows.map((r) => (
        <label key={r.id}>
          {r.id} · 上限 {r.cap}
          <Input
            value={values[r.id] || ""}
            onChange={(e) => set({ ...values, [r.id]: e.target.value })}
          />
        </label>
      ))}
      <Input
        placeholder="凭据编号与分摊依据"
        maxLength={300}
        value={note}
        onChange={(e) => write(e.target.value)}
      />
      <Popconfirm
        title="确认整组金额与凭证一致？"
        onConfirm={() => send("allocate", { digest: g.digest, items, note })}
      >
        <Button disabled={!ok || !note.trim() || busy}>整组审批</Button>
      </Popconfirm>
    </details>
  );
}
function Exam({ lab, send, busy }: { lab: Row; send: Send; busy: boolean }) {
  const { message } = App.useApp();
  const [question, q] = useState(""),
    [expected, e] = useState("");
  const pending = lab.jobs.some((j: Row) =>
    ["queued", "running"].includes(j.state),
  );
  return (
    <section>
      <h2>回归题库与质量门禁</h2>
      <p>
        16 道冻结题 + {lab.questions.length} 道在线题。逐题调用 OpenAI，每轮最多{" "}
        {3 * (16 + lab.questions.length)} 次生成。仅使用公开材料。
      </p>
      <div className="pairs">
        <Input
          placeholder="公开问题"
          value={question}
          maxLength={512}
          onChange={(x) => q(x.target.value)}
        />
        <Input
          placeholder="参考答案（JSON）"
          value={expected}
          maxLength={256}
          onChange={(x) => e(x.target.value)}
        />
      </div>
      <Button
        disabled={busy || !question.trim() || !expected.trim()}
        onClick={async () => {
          try {
            JSON.parse(expected);
          } catch {
            message.error("请填写合法 JSON，字符串需要双引号");
            return;
          }
          if (await send("exam", { action: "save", question, expected })) {
            q("");
            e("");
          }
        }}
      >
        保存题目
      </Button>{" "}
      <Popconfirm
        title="占用空闲研发项目，临时切换模型并产生费用，继续吗？"
        onConfirm={() => send("exam", { action: "run" })}
      >
        <Button
          type="primary"
          disabled={busy || pending || lab.questions.length > 40}
        >
          创建付费评测
        </Button>
      </Popconfirm>
      {lab.questions.map((t: Row) => (
        <p key={t.id}>
          {t.question} · {t.expected}{" "}
          <Button
            size="small"
            onClick={() => {
              q(t.question);
              e(t.expected);
            }}
          >
            编辑答案
          </Button>
          <Button
            size="small"
            disabled={busy}
            onClick={() => send("exam", { action: "retire", id: t.id })}
          >
            移出题库
          </Button>
        </p>
      ))}
      {lab.jobs.map((j: Row) => {
        const r = JSON.parse(j.result || "{}");
        return (
          <details key={j.id}>
            <summary>
              #{j.id}　{j.state}　{r.reason || "等待空闲工作区"}　
              {r.full != null &&
                "GPT-4.1 " +
                  r.full +
                  "/" +
                  r.total +
                  " · mini " +
                  r.mini +
                  "/" +
                  r.total}
            </summary>
            <p>
              题库指纹 {r.digest} · 提示词 v{r.promptVersion || 1}
            </p>
            {j.state === "error" && (
              <p>
                请求异常，已保存 {r.rows?.length || 0}{" "}
                道题的记录。请按任务时间和请求号查询费用，未自动补跑。
              </p>
            )}
            {(r.rows || [])
              .filter(
                (x: Row) => !x.full?.ok || !x.mini?.ok || x.auto?.ok === false,
              )
              .map((x: Row) => (
                <p key={x.index}>
                  {x.question} · 参考 {JSON.stringify(x.expected)}
                  <br />
                  {["full", "mini", "auto"].map((k) =>
                    x[k] && !x[k].ok ? (
                      <span key={k}>
                        {x[k].model} · {x[k].answer || "未留存答案"} ·{" "}
                        {x[k].rid || "无请求号"}
                        <br />
                      </span>
                    ) : null,
                  )}
                </p>
              ))}
          </details>
        );
      })}
    </section>
  );
}
function Notifications({ d }: { d: Row }) {
  const [active, set] = useState(false),
    [delay, change] = useState(15);
  useEffect(() => {
    if (!active) return;
    const ping = () => {
      for (const a of d.alerts || []) {
        if (a.state !== "firing") continue;
        const key = "incident/" + a.name,
          now = Date.now(),
          start = Number(sessionStorage.getItem(key) || 0);
        if (!start) {
          sessionStorage.setItem(key, String(now));
          new Notification("Nexus 告警", { body: a.name });
        } else if (
          now - start >= delay * 60000 &&
          !sessionStorage.getItem(key + "/sent")
        ) {
          new Notification("Nexus 持续告警", { body: a.name });
          sessionStorage.setItem(key + "/sent", "1");
        }
      }
      for (const key of Object.keys(sessionStorage).filter((k) =>
        k.startsWith("incident/"),
      )) {
        if (
          !(d.alerts || []).some(
            (a: Row) => a.state === "firing" && key.split("/")[1] === a.name,
          )
        )
          sessionStorage.removeItem(key);
      }
    };
    ping();
    const id = setInterval(ping, 30000);
    return () => clearInterval(id);
  }, [d, active, delay]);
  return (
    <section>
      <h2>告警通知与升级</h2>
      <p>
        站内事件始终可查。桌面提醒仅在此页开启期间运行，持续触发后再提醒一次。
      </p>
      <select
        aria-label="升级时间"
        value={delay}
        onChange={(e) => change(+e.target.value)}
      >
        {[5, 15, 30].map((n) => (
          <option key={n} value={n}>
            {n} 分钟
          </option>
        ))}
      </select>{" "}
      <Button
        disabled={!("Notification" in window)}
        onClick={async () =>
          set(!active && (await Notification.requestPermission()) === "granted")
        }
      >
        {active ? "停用桌面提醒" : "开启桌面提醒"}
      </Button>
      {(d.alerts || [])
        .filter((a: Row) => a.state !== "inactive")
        .map((a: Row) => (
          <p key={a.name}>
            {a.name} · {a.state} ·{" "}
            {/queue|batch|worker/i.test(a.name)
              ? "检查积压与工作槽"
              : /budget|cost/i.test(a.name)
                ? "检查冻结金额与预算"
                : "对照网关失败率与上游耗时"}
          </p>
        ))}
    </section>
  );
}
export function Workbench({
  path,
  d,
  send,
  busy,
}: {
  path: string;
  d: Row;
  send: Send;
  busy: boolean;
}) {
  const [threshold, set] = useState(0.9);
  const [issuer, setIssuer] = useState("正在检查企业登录状态");
  useEffect(()=>{
    if(path!=="/access")return
    const abort=new AbortController()
    fetch("/admin/v1/sso",{signal:abort.signal}).then(r=>{
      if(!r.ok)throw Error()
      return r.json()
    }).then(s=>setIssuer(s.enabled?"已启用 · "+s.issuer:"未配置，使用本地账号"))
      .catch(()=>{if(!abort.signal.aborted)setIssuer("状态不可用")})
    return ()=>abort.abort()
  },[path])
  if (path === "/incidents") return <Notifications d={d} />;
  if (path === "/cache") {
    const accepted = d.matches.filter((r: Row) => r.similarity >= threshold);
    return (
      <section>
        <h2>检索阈值回放</h2>
        <label>
          候选阈值 {threshold.toFixed(3)}{" "}
          <input
            type="range"
            min=".7"
            max="1"
            step=".001"
            value={threshold}
            onChange={(e) => set(+e.target.value)}
          />
        </label>
        <p>
          最近 {d.matches.length} 条有相似度的记录中，保留 {accepted.length}{" "}
          条，其中已标错 {accepted.filter((r: Row) => r.rejected_by).length}{" "}
          条。仅回放已有候选，不修改网关。
        </p>
        {d.clusters.slice(0, 8).map((r: Row) => (
          <div className="rank" key={r.cluster_id}>
            <span>
              {r.cache_task} · {r.cluster_id.slice(0, 6)}
            </span>
            <meter max={r.calls} value={r.hits} />
            <span>{r.variants} 种问法</span>
          </div>
        ))}
      </section>
    );
  }
  if (path === "/") {
    const rows = d.points.slice(-16, -1),
      sum = (k: string) =>
        rows.reduce((a: number, x: Row) => a + Number(x[k] || 0), 0);
    const offline = d.nodes.filter((x: Row) => !x.online).length;
    const wait = Math.max(0, ...d.lanes.map((x: Row) => +x.age || 0));
    return (
      <section>
        <h2>近 15 分钟运行健康度</h2>
        <p>
          {sum("calls")
            ? Math.max(
                0,
                Math.round(
                  100 * (1 - sum("errors") / sum("calls")) -
                    20 * offline -
                    Math.min(20, wait / 3),
                ),
              ) + " / 100"
            : "无调用样本"}
          　成功率计分，每个离线节点扣 20，排队每 3 秒扣 1（最多 20）。
        </p>
        <p>
          每分钟 Token 峰值 {Math.max(0, ...rows.map((r: Row) => +r.tokens))} ·{" "}
          {offline
            ? "优先检查节点心跳"
            : wait > 30
              ? "优先检查工作池容量"
              : sum("errors")
                ? "存在失败，请按请求号核对上游响应"
                : "未发现上述异常"}
        </p>
      </section>
    );
  }
  if (path === "/nodes")
    return (
      <section>
        <h2>工作量与积压</h2>
        {d.lanes.length
          ? d.lanes.map((r: Row) => (
              <div className="rank" key={r.priority}>
                <span>优先级 {r.priority}</span>
                <meter
                  value={r.waiting}
                  max={Math.max(1, r.waiting + r.running)}
                />
                <span>
                  {r.units} 单位 · {r.age || 0}s
                </span>
              </div>
            ))
          : "队列为空"}
        <p>
          按输入字节和输出上限估计工作量，老化后增加领取槽位。失败明细见告警处置，安全重放需使用原密钥。
        </p>
      </section>
    );
  if (path === "/access")
    return (
      <section>
        <h2>身份与部署</h2>
        <p>
          在顶部「租户与权限」查看成员角色与授权记录。平台管理员可开通项目和指定负责人，负责人可在本租户内限定成员的项目范围与有效期。
        </p>
        <p>
          企业 OIDC · {issuer}。集群同步以网关心跳为准。
        </p>
        {d.deployment?.nodes.map((n: Row) => (
          <Tag key={n.node} color={n.online ? "green" : "red"}>
            {n.node} · v{n.version} · {n.online ? "在线" : "离线"}
          </Tag>
        ))}
      </section>
    );
  if (path === "/billing")
    return (
      <section>
        <h2>多笔费用审批</h2>
        {d.lab?.sync?.map((s: Row) => (
          <p key={s.checked}>
            自动同步 ·{" "}
            {s.state === "disabled"
              ? "未配置账单来源"
              : s.state === "ok"
                ? "成功"
                : "失败，等待重试"}
            　最近成功 {s.success || "暂无"}
          </p>
        ))}
        <p>
          已匹配供应商金额的账单行（最近 200 行）{" "}
          {d.invoices.filter((x: Row) => x.usd != null).length} · 可分摊{" "}
          {d.lab?.groups.length || 0} 组。仅显示已结束且差额明确的账期。
        </p>
        {d.lab?.groups.map((g: Row) => (
          <Allocation key={g.model + g.billed} g={g} send={send} busy={busy} />
        ))}
      </section>
    );
  if (path === "/benchmark" && d.lab)
    return <Exam lab={d.lab} send={send} busy={busy} />;
  if (path === "/routing" && d.result) {
    const rows: Row[] = JSON.parse(d.result).rows || [];
    const ranked = [...new Set(rows.map((x) => x.model))]
      .map((model) => {
        const group = rows.filter((x) => x.model === model);
        return {
          model,
          score:
            group.reduce((a, r) => a + r.correct, 0) /
            Math.max(
              1,
              group.reduce((a, r) => a + r.total, 0),
            ),
          usd: group.reduce((a, r) => a + r.usd, 0),
          best: [...group]
            .sort((a, b) => b.correct / b.total - a.correct / a.total)
            .slice(0, 3)
            .map((x) => x.category),
        };
      })
      .sort((a, b) => b.score - a.score);
    return (
      <section>
        <h2>模型质量排名与费用</h2>
        <details>
          <summary>固定专项报告 · 信息提取灰度前后对照</summary>
          {[beforeTrial, afterTrial].map((trial, i) => {
            const rows: Row[] = trial.rows;
            const a = rows.filter((r) => r.auto);
            return (
              <p key={i}>
                {i ? "规则修正后" : "规则修正前"} · 正确{" "}
                {a.filter((r) => r.auto.correct).length}/{rows.length} · mini{" "}
                {a.filter((r) => r.auto.model === "gpt-4.1-mini").length} 次 ·
                自动路由 ${a.reduce((v, r) => v + r.auto.usd, 0).toFixed(7)} ·
                全量 GPT-4.1 $
                {rows.reduce((v, r) => v + r.full.usd, 0).toFixed(7)}
              </p>
            );
          })}
          <p>同题复测，仅用于诊断格式规则。已恢复观察模式。</p>
        </details>
        {ranked.map((r, i) => (
          <p key={r.model}>
            {i + 1}　{r.model} · {(r.score * 100).toFixed(2)}% · 已估 $
            {r.usd.toFixed(5)} · 得分最高的题型 {r.best.join("、")}
          </p>
        ))}
      </section>
    );
  }
  return null;
}
export function SessionPanel({
  token,
  name,
  setName,
}: {
  token: string;
  name: string;
  setName: (x: string) => void;
}) {
  const [data, show] = useState<Row>();
  const { message } = App.useApp();
  async function read(remove = false) {
    try {
      const r = await fetch("/v1/memory", {
        method: remove ? "DELETE" : "POST",
        headers: {
          Authorization: "Bearer " + token,
          "X-Expected-Project": "1",
          "X-Nexus-Session": name,
        },
      });
      if (!r.ok) throw Error();
      show(await r.json());
    } catch {
      message.error("无法访问会话，请检查名称和密钥");
    }
  }
  return (
    <details>
      <summary>服务端摘要历史与长期偏好</summary>
      <p>
        同一密钥与会话名可读取。格式示例「记住：城市=杭州」，同名新值覆盖旧值。最长
        7 天，受密钥期限限制。删除后请同时清除本地对话，防止再次提取。
      </p>
      <Input
        value={name}
        maxLength={80}
        onChange={(e) => {
          show(undefined);
          setName(e.target.value.replace(/[^a-zA-Z0-9_-]/g, ""));
        }}
      />
      <Button disabled={!name || !token} onClick={() => read()}>
        读取会话
      </Button>
      <Popconfirm
        title="删除此会话的服务端偏好和摘要？"
        onConfirm={() => read(true)}
      >
        <Button danger disabled={!name || !token}>
          遗忘会话
        </Button>
      </Popconfirm>
      {data && (
        <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {data.deleted != null
            ? "已删除 " + data.deleted + " 条"
            : JSON.stringify(data.Facts) +
              "\n" +
              (data.History || []).join("\n")}
        </p>
      )}
    </details>
  );
}
