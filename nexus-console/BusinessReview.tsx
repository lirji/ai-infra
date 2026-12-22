import {Alert,Button,Space} from "antd"
import {useEffect,useRef} from "react"
import type {Route} from "./ModelRoute"

type Target={project:number;revision:number;model:string}
type Metrics={cases:number;calls:number;score:number;firstP95Ms:number;p95Ms:number;usdPerSuccess:string}
type Pair<T>={oracle:T;candidate:T}
type Review={runId:string;decision:"REVIEW";targets:Pair<Target>;observations:Pair<Metrics>}
export type Evidence={scope:string;message:string;review?:Review;summary?:string}

// 隔离样本仅展示实测延迟、模拟输入和通过数，不能生成候选授权。
function sandboxSummary(raw:string) {
  const data=JSON.parse(raw)
  if(data.decision!=="SANDBOX" || !data.observations)return undefined
  const rows=["oracle","candidate"].map(side=>{
    const row=data.observations[side], warm=data.paired?.[side]
    const metrics=[row.cases,row.passed,row.p95Ms,row.simulatedInputUnits]
    if(warm)metrics.push(warm.cases,warm.p95Ms)
    if(!metrics.every(n=>Number.isSafeInteger(n)&&n>=0) || row.passed>row.cases)throw Error()
    const paired=warm?" · 预热后 "+warm.cases+" 例 P95 "+warm.p95Ms+" ms":""
    return (side==="oracle"?"基线":"候选")+"通过 "+row.passed+"/"+row.cases+
      " 例 · 模拟输入 "+row.simulatedInputUnits+" · P95 "+row.p95Ms+" ms"+paired
  })
  return rows.join("。")
}

function parse(raw:string):Review {
  const report=JSON.parse(raw)
  if(report.decision==="SANDBOX")throw Error("隔离回放仅供调试，不能用于放量")
  if(report.decision==="HOLD")throw Error("业务评测未通过，请核对用量和质量")
  if(report.decision!=="REVIEW"||!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(report.runId))throw Error()
  for(const side of ["oracle","candidate"]){
    const target=report.targets[side], row=report.observations[side]
    if(![target.project,target.revision].every(x=>Number.isSafeInteger(x)&&x>0)
        || typeof target.model!=="string" || !/^[a-zA-Z0-9._/-]{1,128}$/.test(target.model)
        || ![row.cases,row.calls,row.firstP95Ms,row.p95Ms].every(x=>Number.isSafeInteger(x)&&x>=0)
        || row.cases<5 || row.calls<row.cases || !Number.isFinite(row.score) || row.score<0 || row.score>1
        || typeof row.usdPerSuccess!=="string" || !/^\d+(\.\d+)?(E[-+]?[0-9]+)?$/.test(row.usdPerSuccess)
        || !Number.isFinite(Number(row.usdPerSuccess)))throw Error()
  }
  const {oracle:a,candidate:b}=report.observations
  if(a.cases!==b.cases || b.score<a.score || b.p95Ms>a.p95Ms*1.1 || b.firstP95Ms>a.firstP95Ms*1.1
      || Number(b.usdPerSuccess)>Number(a.usdPerSuccess))throw Error("候选质量、延迟或成本未通过复核")
  return report
}

// 本地复核只能缩小可选范围。授权、路由版本与策略检查仍由服务端负责。
export function reviewTarget(evidence:Evidence|undefined,project:number,active:Route,models:string[]) {
  if(!evidence)return undefined
  if(!evidence.review)return null
  const {oracle:a,candidate:b}=evidence.review.targets
  if(a.project!==project || a.revision!==(active.baseline??active.revision) || a.model!==(active.baseline?active.stable:active.model)
     || b.project!==project || b.revision===a.revision)return null
  if(active.baseline)return b.model===active.model && b.revision===active.revision ? b.model : null
  return models.includes(b.model)?b.model:null
}

export default function BusinessReview({scope,value,onChange,target}:{
  scope:string;value?:Evidence;onChange:(v?:Evidence)=>void;target?:string|null
}){
  const serial=useRef(0)
  useEffect(()=>()=>{serial.current++},[scope])
  const input=useRef<HTMLInputElement>(null)
  const report=value?.review
  async function load(file:File){
    const id=++serial.current
    onChange({scope,message:"正在核对报告"})
    let review:Review|undefined, summary:string|undefined, message="业务报告格式不完整"
    try{
      if(file.size>262144)throw Error("报告超过 256 KB")
      const text=await file.text()
      summary=sandboxSummary(text)
      review=parse(text)
    }catch(error){
      if(error instanceof Error && error.constructor===Error && error.message)message=error.message
    }
    if(id===serial.current)onChange({scope,review,message,summary})
  }
  return <div style={{marginBlock:"12px"}}>
    <Space wrap>
      <input ref={input} type="file" accept=".json" hidden aria-label="业务评测 JSON"
        onChange={e=>{const file=e.target.files?.[0];e.target.value="";if(file)void load(file)}}/>
      <Button onClick={()=>input.current?.click()}>导入业务评测</Button>
      {value && <Button type="link" onClick={()=>{serial.current++;onChange()}}>移除报告</Button>}
      <span>仅在本页复核，文件不会上传。发布前请核验原始记录。</span>
    </Space>
    {value && <Alert style={{marginTop:10,overflowWrap:"anywhere"}} showIcon type={target?"info":"warning"}
      message={!report?value.message:target?"待人工复核 · "+target:"项目、版本或候选模型不匹配，请重新评测"}
      description={value.summary??(report && <>
        {(["oracle","candidate"] as const).map(side=>{
          const row=report.observations[side], model=report.targets[side]
          return <p key={side}>{side==="oracle"?"基线":"候选"} · 项目 {model.project} / v{model.revision} · {model.model}
            {" · "}{row.cases} 例 · 得分 {row.score.toFixed(3)} · 首帧 / 总耗时 P95 {row.firstP95Ms} / {row.p95Ms} ms
            {" · $"}{row.usdPerSuccess} / 成功任务</p>
        })}
        运行编号 {report.runId}
      </>)}/>}
  </div>
}
