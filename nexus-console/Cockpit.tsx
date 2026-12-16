import { useEffect, useState } from "react";
import { Button, Tag } from "antd";
import { Link } from "react-router-dom";
import { localEndpoint } from "./endpoints";

const clock = (time: string) => new Date(time).toLocaleString("zh-CN", {
  timeZone: "Asia/Shanghai", hour12: false,
});

type Summary = {
  recent_calls:number; recent_tokens:number; sampled: string; calls: number; projects: number; errors: number; limited: number;
  p95?: number; hits: number; vectors: number; saved: number; blocked: number;
};

export function Cockpit({ data: d, refresh, loading }: {
  data: Summary; refresh: () => void; loading: boolean;
}) {
  const [full,setFull]=useState(false);
  const [failed,setFailed]=useState(false);
  useEffect(()=>{
    const sync=()=>setFull(!!document.fullscreenElement);
    document.addEventListener("fullscreenchange",sync);
    return ()=>document.removeEventListener("fullscreenchange",sync);
  },[]);
  return <section className="cockpit">
    <div className="line">
      <h2>全局实时驾驶舱</h2>
      {document.fullscreenEnabled&&<Button size="small" onClick={async e=>{
        const studio=e.currentTarget.closest(".studio");
        try{
          setFailed(false);
          if(document.fullscreenElement)await document.exitFullscreen();
          else await studio?.requestFullscreen();
        }catch{setFailed(true);}
      }}>{full?"退出全屏":"全屏大屏"}</Button>}
      {failed&&<small>浏览器未允许全屏</small>}
      <Button size="small" onClick={refresh} loading={loading}>刷新业务数据</Button>
    </div>
    <div className="sample-time">全部项目 · 近 15 分钟 · 北京时间 {clock(d.sampled)}</div>
    <div className="trend-summary">
      <span>近 60 秒平均 QPS <b>{(d.recent_calls/60).toFixed(2)}</b></span>
      <span>成功输出 Token / 秒 <b>{(d.recent_tokens/60).toFixed(2)}</b></span>
    </div>
    <div className="runtime-nodes">
      <article><span>请求总量</span><strong>{d.calls.toLocaleString()}</strong>涉及 {d.projects} 个项目</article>
      <article><span>服务端错误</span><strong className={d.errors ? "fault" : ""}>{d.errors}</strong>另有限流 {d.limited} 次</article>
      <article><span>成功请求 P95</span><strong>{d.p95 == null ? "—" : d.p95 + " ms"}</strong>仅统计 HTTP 2xx</article>
      <article><span>缓存复用占全部请求</span><strong>{d.calls ? (100*d.hits/d.calls).toFixed(1)+"%" : "—"}</strong>
        命中 {d.hits} 次，含向量 {d.vectors} 次</article>
    </div>
    <div className="line">
      <span>预估节省 ${Number(d.saved).toFixed(6)}　隔离或标错 {d.blocked} 次</span>
      <Link to="/diagnosis">排查当前项目</Link>
    </div>
    <small>每 10 秒读取已入库的网关决策，延迟上报可能影响统计。{!d.calls && "窗口内暂无请求记录。"}</small>
  </section>;
}

const hints = {
  upstream: "上游返回错误，核对供应商状态和配额",
  limit: "请求受限，检查项目额度与并发上限",
  access: "访问被拒，核对密钥有效期与项目权限",
  queue: "排队占耗时至少一半，检查积压和工作节点",
  admission: "准入等待占耗时至少一半，检查并发和连接池",
  header: "响应头等待占耗时至少一半，核对上游延迟",
  unknown: "证据不足，按请求编号核对网关日志",
};

type Evidence = {
  request: string; created: string; status: number; node: string; reason: string;
  policy: number; signal: keyof typeof hints; duration: number; trace_id?: string;
  upstream_status?: number; queue_ms?: number; admission_ms?: number; header_ms?: number;
  changed?: string; action?: string; version?: number;
};

export function Diagnosis({ rows }: { rows: Evidence[] }) {
  return <section className="evidence">
    <h2>当前项目 · 故障线索</h2>
    <p>近 24 小时最近 20 条失败或耗时至少 1 秒的请求。展开查看决策日志与链路。前 5 分钟的最近一次变更仅供比对。</p>
    {!rows.length && <span>窗口内没有符合条件的记录。</span>}
    {rows.map(r => <details key={r.request}>
      <summary><Tag color={r.status >= 500 ? "error" : "warning"}>{r.status}</Tag>
        {clock(r.created)} · {r.node} · {r.duration} ms　{hints[r.signal]}</summary>
      <p>策略 v{r.policy} · {r.reason} · 上游状态 {r.upstream_status || "—"}<br/>
        排队 {r.queue_ms ?? "—"} ms　准入 {r.admission_ms ?? "—"} ms　响应头 {r.header_ms ?? "—"} ms<br/>
        {r.changed ? clock(r.changed)+" · "+r.action+" v"+r.version : "未发现关联变更"}</p>
      请求编号 {r.request}　
      {r.trace_id && /^[a-f0-9]{32}$/.test(r.trace_id)
        ? <a target="_blank" rel="noreferrer" href={localEndpoint("15")+"/trace/"+r.trace_id}>查看链路 ↗</a>
        : "无链路编号"}
    </details>)}
  </section>;
}
