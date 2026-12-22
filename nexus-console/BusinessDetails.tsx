import {useState} from "react"
import {Button,Drawer,Tag} from "antd"
import "./business-details.css"

type Span={storeMs?:number;status?:number;queueMs?:number;firstMs?:number;app:string;step:string;start:number;ms:number;tokens:number;usd:string}
type App={app:string;calls:number;tokens:number;p95Ms:number;usd:string}
type Suite={
  artifactDigest?:string;portfolio:Record<string,number>;version:string;contract:string;tasks:number;textCalls:number
  quality:{recall3:number;mrr:number};delta:{reused:number;added:number;removed:number;restored:number}
  work:{reranks:number;rerankHits:number;embeddingHits:number;embeddings:number}
  operations:{toolCalls?:number;distribution?:Record<string,{count:number;total:string;peak:string}>;apps:App[];usd:string;usdPerTask:string;traces:{app:string;ms:number;calls:number;spans:Span[]}[]}
}
const names:Record<string,string>={linked:"两跳检索与授权",tenant:"租户",department:"部门",user:"用户",step:"调用步骤",customer:"客服检索",rag:"知识库",dialog:"多轮",agent:"工具调用",sql:"数据分析",workflow:"审批权限",security:"租户隔离",fault:"认证故障"}

export default function BusinessDetails({suite:s}:{suite:Suite}){
  const [open,show]=useState(false)
  const [index,select]=useState(0)
  const costs=s.operations
  const trace=costs.traces[index]??costs.traces[0]
  return <>
    <Button size="small" onClick={()=>show(true)}>查看明细</Button>
    <Drawer title="业务评测明细" width={660} open={open} onClose={()=>show(false)}>
      <section className="business-details">
        <Tag>隔离回放 · 模拟用量与费用</Tag>
        <h3>场景覆盖</h3>
        <div className="coverage">{Object.entries(s.portfolio).map(([key,n])=>
          <div key={key}>{names[key]??key}<b>{n}</b></div>)}</div>
        <h3>知识检索</h3>
        <p>Recall@3 {(100*s.quality.recall3).toFixed(1)}% · MRR {s.quality.mrr.toFixed(4)} · 重排 {s.work.reranks}/{s.work.embeddings} 次</p>
        <p>向量缓存命中 {s.work.embeddingHits} 次 · 重排缓存命中 {s.work.rerankHits} 次</p>
        <p>文档复用 {s.delta.reused} · 新增 {s.delta.added} · 移除 {s.delta.removed} · 恢复 {s.delta.restored}</p>
        <details><summary>查看知识库和评测版本</summary><p>知识库 {s.version}</p><p>评测 {s.contract}</p>{s.artifactDigest&&<p>制品 {s.artifactDigest}</p>}</details>
        <h3>应用成本</h3>
        <p>{s.tasks} 个任务 · {s.textCalls} 次文本调用 {costs.toolCalls ? `· ${costs.toolCalls} 次订单工具调用 ` : ""}· 合计 ${costs.usd} · 每任务 ${costs.usdPerTask}</p>
        <div className="costs" tabIndex={0}><table><thead><tr><th>应用</th><th>次数</th><th>Token</th><th>P95</th><th>模拟费用</th></tr></thead>
          <tbody>{costs.apps.map(a=><tr key={a.app}><td>{a.app}</td><td>{a.calls}</td><td>{a.tokens}</td><td>{a.p95Ms} ms</td><td>${a.usd}</td></tr>)}</tbody>
        </table></div>
        {costs.distribution&&<details><summary>各维度模拟费用分布</summary>
          {Object.entries(costs.distribution).map(([name,d])=><p key={name}>{names[name]} · {d.count} 组 · 已归属 ${d.total} · 单组最高 ${d.peak}</p>)}
        </details>}
        <h3>最慢任务的调用时间线</h3>
        <div className="trace-actions">{costs.traces.map((t,i)=>
          <Button key={t.app} size="small" aria-pressed={i===index} type={i===index?"primary":"default"} onClick={()=>select(i)}>{t.app}</Button>)}</div>
        {trace&&<>
          <p>从首次请求起共 {trace.ms} ms · 展示 {trace.spans.length}/{trace.calls} 次调用，条长表示本次调用耗时</p>
          {trace.spans.map((span,i)=><div className="trace-span" key={i}>
            {span.storeMs!=null ? <div><b>订单查询</b> · +{span.start} ms · HTTP {span.status} · 工具 {span.ms} ms · 其中数据库读取与映射 {span.storeMs} ms</div> :
            <div><b>{span.step}</b> · +{span.start} ms · 耗时 {span.ms} ms{span.queueMs!=null&&` · 排队 ${span.queueMs} ms`}{span.firstMs!=null&&` · 首包 ${span.firstMs} ms`} · {span.tokens} Token · ${span.usd}</div>}
            <div className="trace-track"><div style={{marginLeft:100*span.start/Math.max(1,trace.ms)+"%",width:100*span.ms/Math.max(1,trace.ms)+"%"}}/></div>
          </div>)}
        </>}
      </section>
    </Drawer>
  </>
}
