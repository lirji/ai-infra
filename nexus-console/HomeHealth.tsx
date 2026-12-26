import {useQuery} from "@tanstack/react-query"
import {Link} from "react-router-dom"
import {Spin} from "antd"
import {Pulse} from "./OperationsLive"
import type {Row} from "./OperationsTable"
import {ReadError,http} from "./Shell"
import "./operations-dashboard.css"

// 首页和只读监控共用同一份授权查询，避免为健康摘要加载审批、题库和账务模块。
export default function HomeHealth({base,auth,workspace=false,platform=false}:{base:string;auth:string;workspace?:boolean;platform?:boolean}){
  const q=useQuery<Row>({
    queryKey:["ops",base,"/"],
    refetchInterval:5000,
    queryFn:async({signal})=>(await http.get(base+"/ops/live",{headers:{Authorization:auth},signal})).data,
  })
  if(q.isError)return <ReadError error={q.error} retry={()=>q.refetch()}/>
  if(!q.data)return <Spin/>
  return <div className="operations" data-area="live">
    <Health data={q.data} workspace={workspace} platform={platform}/><Pulse d={q.data} path="/" showNodes={workspace&&platform}/>
  </div>
}

function Health({data,workspace,platform}:{data:Row;workspace:boolean;platform:boolean}){
  // 仅完整分钟参与评分，节点和队列取最新快照。
  const rows:Row[]=data.points.slice(-16,-1)
  const sum=(key:string)=>rows.reduce((total,r)=>total+Number(r[key]??0),0)
  const calls=sum("calls"), errors=sum("errors")
  const offline=data.nodes.filter((node:Row)=>!node.online).length
  const wait=Math.max(0,...data.lanes.map((lane:Row)=>Number(lane.age??0)))
  const score=calls?Math.max(0,Math.round(100*(1-errors/calls)-20*offline-Math.min(20,wait/3))):null
  const warning=offline||wait>30||errors
  const advice=offline?"优先检查节点心跳":wait>30?"优先检查工作池容量":
    errors?"存在失败，请按请求号核对上游响应":!calls?"无调用样本":!data.nodes.length?"暂无网关节点数据，评分仅供参考":"未发现上述异常"
  return <section className="healthSummary">
    <div className="opline">
      <h2>近 15 分钟运行健康度</h2>
      <details>
        <summary>计分规则</summary>
        取最近 15 个完整分钟的成功率百分值，每个离线节点扣 20 分，排队每 3 秒扣 1 分（最多 20 分）。
      </details>
    </div>
    <dl>
      <div><dt>健康评分</dt><dd className="score"><svg width="30" height="30" viewBox="0 0 36 36" aria-hidden="true"><circle cx="18" cy="18" r="15"/><circle cx="18" cy="18" r="15" pathLength="100" strokeDasharray={(score??0)+" 100"}/></svg>{score??"—"}<small> / 100</small></dd></div>
      <div><dt>请求次数</dt><dd>{calls.toLocaleString()}</dd></div>
      <div><dt>失败次数</dt><dd className={errors?"attention":""}>{errors}</dd></div>
      <div><dt>每分钟 Token 峰值</dt><dd>{Math.max(0,...rows.map(r=>Number(r.tokens??0))).toLocaleString()}</dd></div>
      <div><dt>当前离线节点</dt><dd className={offline?"attention":""}>{data.nodes.length?offline:"—"}</dd></div>
      <div><dt>最长排队（秒）</dt><dd>{data.lanes.length?wait:"—"}</dd></div>
    </dl>
    <div className={warning?"healthHint attention":"healthHint"}>
      <span>{advice}</span>
      {workspace&&(offline&&platform?<Link to="/nodes">检查网关 →</Link>:
        wait>30&&platform?<Link to="/queue">查看队列 →</Link>:<Link to="/usage">查看请求记录 →</Link>)}
    </div>
  </section>
}
