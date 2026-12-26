import {useState} from "react";
import {Link} from "react-router-dom";
import {Button,Modal,Tag} from "antd";
import {grid,time,type Row} from "./OperationsTable";

function Capacity({points}:{points:Row[]}) {
  const [growth,setGrowth]=useState(25);
  const history=points.slice(0,-1);
  if(!history.some(p=>p.service_ms>0))return <p>暂无完整分钟的生成耗时，暂不估算容量。</p>;
  const peak=Math.max(...history.map(p=>p.service_ms))/60000;
  const slots=Math.ceil(peak*(1+growth/100)/0.7);
  return <details>
    <summary>容量估算 · 峰值分钟平均并发 {peak.toFixed(2)}</summary>
    <label>预计流量增长 {growth}%　
      <input aria-label="预计流量增长" type="range" min={0} max={200} step={5}
        value={growth} onChange={e=>setGrowth(Number(e.target.value))}/>
    </label>
    <p>按 70% 目标利用率预留 {slots} 个生成槽，约需 {Math.ceil(slots/8)} 个八槽网关。</p>
    <p>按本项目最近 59 个完整分钟的请求耗时总和折算。未计入秒级突发、其他项目和上游配额，不会自动扩缩容。</p>
  </details>
}

export function Diagnostics({rows}:{rows:Row[]}) {
  const [item,select]=useState<Row>();
  return <section>
    <h2>慢请求与失败定位</h2>
    <p>近 24 小时优先列出失败请求，再按耗时展示至少 1 秒的请求，最多 50 条。关联操作仅供排查。</p>
    {grid(rows,"created node model status duration diagnosis",r=><Button size="small" onClick={()=>select(r)}>回放链路</Button>)}
    <Modal title="请求链路回放" open={!!item} footer={null} onCancel={()=>select(undefined)}>
      {item&&<>
        <p>网关 {item.node} · 路由 v{item.policy} · {item.reason}</p>
        <p>排队 {item.queue_ms??"—"} ms → 准入 {item.admission_ms??"—"} ms → 等待响应头 {item.header_ms??"—"} ms</p>
        <p>上游 HTTP {item.upstream_status??"—"} · 网关 HTTP {item.status} · 总耗时 {item.duration} ms</p>
        <p>记录前 5 分钟内最近操作　{item.action ? item.action+" · v"+item.version : "未发现"}</p>
        <p style={{overflowWrap:"anywhere"}}>Trace ID　{item.trace||"—"}</p>
        <Link to={"/usage?trace="+item.id}>定位用量记录</Link>
        <p>只读回放，不重发请求。准入前拒绝可能没有用量记录。</p>
      </>}
    </Modal>
  </section>
}

export function Pulse({ d, path, showNodes=true }: { d: Row; path: string; showNodes?:boolean }) {
  const [metric, set] = useState("calls"),
    [hover, focus] = useState<number>();
  const points: Row[] = d.points;
  const selected = hover ?? points.length - 2;
  const current = points[selected];
  const metrics = [
    ["calls", "QPS"],
    ["tokens", "Token / min"],
    ["p95", "P95 · ms"],
    ["ttft", "首字中位 · ms"],
    ["errors", "失败数"],
  ];
  const samples = points.flatMap(p=>p[metric]==null?[]:[Number(p[metric])]);
  const peak = samples.length ? Math.max(...samples) : null;
  const top = Math.max(1, peak??0);
  const display = (value:number|null) => value==null?"—":metric==="calls"?(value/60).toFixed(2):value.toLocaleString();
  const clock = (r: Row) => time(r.bucket).slice(-8, -3);
  return (
    <>
      {path === "/" && (
        <section className="traffic">
          <div className="opline">
            <h2>实时流量</h2>
            <span>近 60 分钟 · 北京时间 · 每 5 秒刷新</span>
          </div>
          <div className="pulse">
            {metrics.map(([k, title]) => (
              <button
                key={k}
                aria-pressed={metric === k}
                onClick={() => set(k)}
              >
                {title}
                <strong>
                  {current[k] == null
                    ? "—"
                    : k === "calls"
                      ? (current[k] / 60).toFixed(2)
                      : current[k].toLocaleString()}
                </strong>
              </button>
            ))}
          </div>
          <div className="opline">
            <span>
              {clock(current)} · {current.calls} 次请求{" "}
              {selected === points.length-1 ? "（当前分钟未结束）" : ""}
            </span>
            <span>
              峰值{" "}
              {display(peak)}
            </span>
          </div>
          <div className="minute" onKeyDown={e=>{
            if(e.key!=="ArrowLeft"&&e.key!=="ArrowRight")return
            e.preventDefault()
            const next=selected+(e.key==="ArrowLeft"?-1:1)
            e.currentTarget.querySelectorAll("button")[next]?.focus()
          }} onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))focus(undefined)}}
            onMouseLeave={e=>{
              const buttons=Array.from(e.currentTarget.querySelectorAll("button"))
              const index=buttons.findIndex(b=>b===document.activeElement)
              focus(index<0?undefined:index)
            }}>
            {points.map((r, i) => (
              <button
                key={i}
                tabIndex={i===selected?0:-1}
                aria-label={clock(r)+" "+metrics.find(([key])=>key===metric)?.[1]+" "+display(r[metric])}
                title={clock(r) + " · " + display(r[metric])}
                onFocus={() => focus(i)}
                onClick={() => focus(i)}
                onMouseEnter={() => focus(i)}
              >
                <i
                  style={{
                    height: Math.max(2, (100 * (r[metric] || 0)) / top) + "%",
                    background:i===selected?"#fff":!r[metric]?"#708c87":metric==="errors"?"#ff967d":"#6deec3",
                  }}
                />
              </button>
            ))}
          </div>
          <div className="opline">
            {[0, 15, 30, 45, 59].map((i) => (
              <span key={i}>{clock(points[i])}</span>
            ))}
          </div>
          <Capacity points={points}/>
        </section>
      )}
      {d.nodes.length > 0 && path !== "/cache" && (
        <section>
          <div className="opline">
            <h2>入口与网关</h2>
            {showNodes&&<Link to="/nodes">集群详情 →</Link>}
          </div>
          <div className="gatewayMap">
            <b>
              统一入口
              <br />
              nexus-chat
            </b>
            {d.nodes.map((n: Row) => (
              <div key={n.node}>
                <Tag color={n.online ? "green" : "red"}>
                  {n.online ? "在线" : "离线"}
                </Tag>
                网关 {n.node} · v{n.version}
                <p>
                  在线进程 {n.workers}　队列 {n.queued}　待上报 {n.backlog}
                </p>
                <div className="heat">{pointsAsLoad(d.patterns, n.node)}</div>
              </div>
            ))}
          </div>
          <small>
            色带按过去 24 小时项目请求量占比绘制。节点共享队列，积压量无需相加。
          </small>
        </section>
      )}
      {path === "/nodes" && (
        <section>
          <h2>批次调度</h2>
          {grid(
            d.lanes,
            "priority batches waiting running failed uncertain age",
          )}
        </section>
      )}
      {path !== "/" && (
        <section>
          <h2>网关与缓存来源 · 24 小时</h2>
          {grid(d.patterns, "node source calls errors ms saved")}
        </section>
      )}
    </>
  );
}
function pointsAsLoad(rows: Row[], node: string) {
  const total = rows.reduce((s, r) => s + r.calls, 0);
  return rows
    .filter((r) => r.node === node)
    .map((r, i) => (
      <i
        key={r.source}
        title={r.source + " · " + r.calls}
        style={{
          width: (100 * r.calls) / total + "%",
          background: ["#1961c5", "#0a9080", "#7c66ba", "#eb9944"][i % 4],
        }}
      />
    ));
}
