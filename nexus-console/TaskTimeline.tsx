import {Alert,Button,Collapse,Empty,Form,Input,Modal,Space,Tag,Timeline,Typography} from "antd";
import {useEffect,useRef,useState} from "react";
import axios from "axios";

type Step = {runRef:string;stepRef:string;parentRef:string|null;kind:string;state:string;
  startedAt:number;finishedAt:number|null;attempt:number;
  refs:{requestId?:string;delivery?:string;policyVersion?:string;toolVersion?:string}};
type Task = {taskId:string;taskRef:string;businessState:string;assisted:boolean|null;complete:boolean;revision:number;stepCount:number;steps:Step[];nextCursor?:string;app:string};
const labels:Record<string,string> = {
  OPEN:"处理中",TRANSFERRED:"已转人工",SOLVED:"已解决",UNSOLVED:"未解决",REOPENED:"已重开",
  UNKNOWN:"待核",STARTED:"执行中",SUCCEEDED:"执行成功",FAILED:"执行失败",DENIED:"已拒绝",
  PLAN:"计划",RETRIEVAL:"检索",INFERENCE:"推理",TOOL:"工具",CHECK:"校验",SUMMARY:"摘要",HUMAN:"人工",
  DELIVERED:"已交付",PARTIAL:"部分交付",NOT_DELIVERED:"未交付",
};
const label=(code?:string)=>labels[code??"UNKNOWN"]??"待核";
const pattern=/^[a-zA-Z0-9_.:-]{1,128}$/;

// 运行跨度按最早开始至最晚结束计算，重叠步骤不重复计时。尚有后页时不能断言运行已结束。
function span(steps:Step[],partial:boolean){
  if(partial)return "加载完全部步骤后计算跨度";
  let start=Infinity,end=-Infinity;
  for(const step of steps){
    if(step.finishedAt==null || !Number.isSafeInteger(step.startedAt) ||
      !Number.isSafeInteger(step.finishedAt) || step.finishedAt<step.startedAt)return "跨度待核";
    start=Math.min(start,step.startedAt);
    end=Math.max(end,step.finishedAt);
  }
  return "跨度 "+(end-start)+" 秒";
}

function Runs({task}:{task:Task}) {
  const groups=new Map<string,Step[]>();
  for (const step of task.steps) {
    if (!groups.has(step.runRef)) groups.set(step.runRef,[]);
    groups.get(step.runRef)!.push(step);
  }
  return <>
    <Space wrap>
      <Typography.Text strong>{task.taskRef}</Typography.Text>
      <Tag color={task.businessState==="SOLVED"?"success":"default"}>{label(task.businessState)}</Tag>
      {task.assisted===null?"人工介入待核":task.assisted?"有人工介入":"未发现人工介入"}
    </Space>
    {!task.complete && <Alert showIcon type="warning" message="仍有待核记录，请先核对来源回执和观察期。"/>}
    {groups.size===0?<Empty description="尚未关联步骤"/>:<Collapse defaultActiveKey={Array.from(groups.keys()).slice(0,1)}
      items={[...groups].map(([run,steps])=>({key:run,label:"运行 "+run+" · "+steps.length+" 步 · "+span(steps,!!task.nextCursor),
        children:<Timeline items={steps.map(s=>({
          color:s.state==="SUCCEEDED"?"green":s.state==="FAILED"?"red":"gray",
          children:<div>
            <Typography.Text strong>{label(s.kind)} · {s.stepRef}</Typography.Text>　{label(s.state)}
            <div>第 {s.attempt} 次尝试 · {s.finishedAt==null?"耗时待核":(s.finishedAt-s.startedAt)+" 秒"}
              {s.parentRef && " · 上级 "+s.parentRef}</div>
            {s.kind==="INFERENCE" && <div>交付状态 · {label(s.refs.delivery)}</div>}
            {s.refs.policyVersion && <div>制度版本 · {s.refs.policyVersion}</div>}
            {s.refs.toolVersion && <div>工具版本 · {s.refs.toolVersion}</div>}
            {s.refs.requestId && <Typography.Text copyable>{s.refs.requestId}</Typography.Text>}
          </div>
        }))}/>
      }))}/>}
  </>;
}

export default function TaskTimeline({base,auth,close}:{base:string;auth:string;close:()=>void}) {
  const active=useRef<AbortController|null>(null);
  const [task,setTask]=useState<Task>();
  const [error,warn]=useState("");
  const [busy,loading]=useState(false);
  function reset(){
    active.current?.abort();
    warn("");loading(false);setTask(undefined);
  }
  useEffect(()=>{reset();return ()=>active.current?.abort()},[auth,base]);
  async function find({app,taskRef}:{app:string;taskRef:string},prior?:Task){
    if(!prior)reset();
    active.current?.abort();
    const source=new AbortController();
    active.current=source;
    loading(true);
    const config={signal:source.signal,timeout:6000,headers:{Authorization:auth,"X-Nexus":"console"}};
    try{
      const row=prior??(await axios.get<{items:Task[]}>(base+"/tasks",{...config,params:{app,taskRef}})).data.items[0];
      if(source.signal.aborted)return;
      if(!row){warn("当前应用下没有匹配的工单。");return}
      if(row.taskRef!==taskRef || row.app!==app)throw Error();
      const {data}=await axios.get<{revision:number;items:Step[];nextCursor?:string}>(
        base+"/tasks/"+encodeURIComponent(row.taskId)+"/steps",{...config,params:{app,cursor:prior?.nextCursor}});
      if(source.signal.aborted)return;
      const steps=[...(prior?.steps??[]),...data.items];
      if(data.revision!==row.revision || !Number.isSafeInteger(data.revision) ||
        (data.nextCursor?steps.length>=row.stepCount:steps.length!==row.stepCount)){
        setTask(undefined);
        warn("工单版本已变化，请重新查询。");
        return;
      }
      setTask({...row,steps,nextCursor:data.nextCursor});
    }catch(e){
      if(source.signal.aborted)return;
      setTask(undefined);
      const status=axios.isAxiosError(e)?e.response?.status:undefined;
      warn(status===403?"当前账号无权查看该应用的工单。":status===409?
        "查询已失效，请重新查询。":"工单读取失败，请重新查询。");
    }finally{
      if(!source.signal.aborted)loading(false);
    }
  }
  return <Modal open title="工单执行记录" footer={null} onCancel={close} width={640}>
    <Form layout="vertical" onFinish={find} onValuesChange={reset}>
      <Form.Item name="app" label="应用代号" rules={[{required:true,pattern,message:"请输入有效的应用代号"}]}>
        <Input maxLength={128}/>
      </Form.Item>
      <Form.Item name="taskRef" label="工单引用" rules={[{required:true,pattern,message:"请输入完整的工单引用"}]}>
        <Input maxLength={128}/>
      </Form.Item>
      <Form.Item><Button aria-label="查询执行记录" htmlType="submit" type="primary" loading={busy}>查询执行记录</Button></Form.Item>
    </Form>
    {error&&<Alert showIcon type="warning" message={error}/>}
    {task&&<Space direction="vertical" size="middle"><Runs task={task}/>
    {task?.nextCursor&&<Space wrap>
      <Typography.Text type="secondary" aria-live="polite">已显示 {task.steps.length} / {task.stepCount} 步</Typography.Text>
      <Button loading={busy} onClick={()=>find(task,task)}>加载更多步骤</Button>
    </Space>}
    </Space>}
  </Modal>;
}
