import {useEffect,useState} from "react"
import {useQuery} from "@tanstack/react-query"
import {Alert,App,Avatar,Badge,Button,Drawer,Form,Input,List,Popconfirm,Radio,Space,Spin,Tabs,Tag} from "antd"
import {UserRound} from "lucide-react"
import type {Identity} from "./Tenancy"
import {http} from "./Shell"
import {issuer} from "./SignOut"

const colors={blue:"#2856d8",green:"#087760",purple:"#7347ba",orange:"#ad520e"}
type Profile={nickname?:string;avatar?:keyof typeof colors}
type Client={client_ip?:string;device?:string;browser:string}
type Device=Client & {id:string;current_session:boolean;last_seen?:string;issued_at?:string;expires_at:string}
type Event=Client & {occurred:string;event:string;login:string;actor:string;warning:boolean}
type Summary={profile:Profile;alert?:Client & {event:string;occurred:string};events?:Event[]}
const titles:Record<string,string>={
  LOGIN:"登录成功",LOGOUT:"退出登录",TERMINATE:"本人下线设备",ADMIN_TERMINATE:"管理员下线设备",
  INVALID:"身份已失效",PASSWORD:"账号或密码错误",LOCKED:"连续失败，已临时锁定",IDENTITY:"统一身份核验失败",DENIED:"无访问权限",
}
const date=(time?:string)=>time?new Date(time).toLocaleString("zh-CN",{hour12:false,timeZone:"Asia/Shanghai"}):"未知"
const device=(x:Client)=>[x.device,x.browser,x.client_ip].filter(Boolean).join(" · ")
function History({events}:{events:Event[]}){
  return <List dataSource={events} pagination={{pageSize:8,simple:true}} renderItem={e=>
    <List.Item><div style={{overflowWrap:"anywhere"}}>
      <strong>{titles[e.event]||e.event}</strong> {e.warning&&<Tag color="orange">{e.event==="LOGIN"?"新环境":"安全提醒"}</Tag>}
      <div>{e.login||"未认证"} {e.actor&&e.actor!==e.login&&" · 操作人 "+e.actor}</div>
      <small>{date(e.occurred)} · {device(e)}</small>
    </div></List.Item>}/>
}

export default function Account({auth,identity,warning,renew}:{
  auth:string;identity:Identity;warning:boolean;renew:()=>void
}){
  const [open,show]=useState(false)
  // 让首屏业务查询先完成，展开抽屉时立即加载，后台提醒错峰刷新。
  const [ready,enable]=useState(false)
  useEffect(()=>{
    const timer=window.setTimeout(()=>enable(true),12000+Math.random()*4000)
    return ()=>clearTimeout(timer)
  },[])
  const [tab,select]=useState("profile")
  const [busy,lock]=useState(false)
  const {message}=App.useApp()
  const base="/admin/v1/account"
  const headers={Authorization:auth}
  const daily=sessionStorage.getItem("nexus.method")==="casdoor"
  const q=useQuery({
    queryKey:["account",auth,"summary"],enabled:open||ready,retry:false,refetchOnWindowFocus:false,refetchInterval:open?30000:120000,
    queryFn:async({signal})=>(await http.get<Summary>(base,{headers,signal,params:{view:"summary"}})).data,
  })
  // 只在对应标签可见时取明细。关闭或换页即丢弃设备和历史，避免下次先展示旧数据。
  const detail=useQuery({
    queryKey:["account",auth,tab],enabled:open&&(tab==="devices"||tab==="events"),
    retry:false,gcTime:0,refetchInterval:30000,refetchOnWindowFocus:false,
    queryFn:async({signal})=>(await http.get<{devices?:Device[];events?:Event[]}>(base,
      {headers,signal,params:{view:tab==="devices"?"devices":"history"}})).data,
  })
  const audit=useQuery({
    queryKey:["account-events",auth],gcTime:0,retry:false,enabled:identity.platform&&open&&tab==="audit",
    queryFn:async({signal})=>(await http.get<Event[]>(base+"/events",{headers,signal})).data,
  })
  const data=q.data
  const alert=data?.alert??data?.events?.find(e=>e.warning&&Date.now()-Date.parse(e.occurred)<86400000)
  const profile=data?.profile
  const name=profile?.nickname|| (identity.login.startsWith("@")?"日常管理员":identity.login)
  const avatar=<Avatar style={{background:colors[profile?.avatar||"blue"]}}>{Array.from(name)[0]}</Avatar>
  async function change(path:string,body:object){
    lock(true)
    try{
      await http.post(base+path,body,{headers})
      message.success(path==="/profile"?"已保存资料":"已撤销控制台会话")
    }catch{message.error("操作未确认，请刷新后核对。")}
    finally{await (path==="/profile"?q.refetch():detail.refetch());lock(false)}
  }
  const retry=<Alert type="warning" message="暂时无法读取账号信息" action={<Button onClick={()=>q.refetch()}>重试</Button>}/>
  const wait=detail.isError?<Button onClick={()=>detail.refetch()}>加载失败，重试</Button>:<Spin/>
  const devices=detail.data?.devices
  return <>
    <Badge dot={!!alert}><Button aria-label="个人中心" title={name+" · 个人中心"} type="text"
      icon={profile?.nickname?avatar:<UserRound size={18}/>} onClick={()=>{show(true);if(ready&&!q.isFetching)void q.refetch()}}/></Badge>
    {warning&&<Alert type="warning" message="会话即将到期" action={<Button size="small" onClick={renew}>重新认证</Button>}/>}
    <Drawer title="个人中心" width={520} open={open} onClose={()=>show(false)}
      extra={<Button loading={q.isFetching||detail.isFetching||audit.isFetching} onClick={()=>{if(tab==="audit"&&identity.platform)void audit.refetch();else if(tab==="devices"||tab==="events")void detail.refetch();else void q.refetch()}}>刷新</Button>}>
      {q.isError?retry:!data?<Spin/>:<>
        <Space>{avatar}<b>{name}</b><Tag>{daily?"Casdoor":identity.login==="admin"?"应急管理员":"控制台"}</Tag></Space>
        <p style={{overflowWrap:"anywhere"}}>账号 · {identity.login}</p>
        {alert&&<Alert showIcon type="warning" message={alert.event==="LOGIN"?"最近 24 小时出现新登录环境":"最近 24 小时出现连续登录失败"}
          description={date(alert.occurred)+" · "+device(alert)} action={<Button onClick={()=>select("devices")}>检查设备</Button>}/>}
        <Tabs activeKey={tab} onChange={select} items={[
          {key:"profile",label:"资料与安全",children:<>
            <Form layout="vertical" initialValues={{avatar:"blue",...profile}} onFinish={v=>change("/profile",v)}>
              <Form.Item name="nickname" label="控制台昵称" rules={[{required:true,whitespace:true,message:"请输入昵称"}]}><Input maxLength={40}/></Form.Item>
              <Form.Item name="avatar" label="头像">
                <Radio.Group>{Object.entries(colors).map(([code,color],i)=><Radio key={code} value={code} aria-label={["蓝色","绿色","紫色","橙色"][i]}>
                  <Avatar style={{background:color}}>{Array.from(name)[0]}</Avatar></Radio>)}</Radio.Group>
              </Form.Item>
              <Button type="primary" htmlType="submit" loading={busy}>保存资料</Button>
            </Form>
            <h3>登录安全</h3>
            {daily?<><Space wrap>
              <Button href={issuer+"/account"} target="_blank" rel="noopener noreferrer">修改密码与账号资料</Button>
              <Button href={issuer+"/mfa/setup?mfaType=app"} target="_blank" rel="noopener noreferrer">绑定验证器 MFA</Button>
            </Space><p>在 Casdoor 中确认当前账号，再修改密码或扫描二维码并输入动态验证码。</p></>:
              <p>{identity.login==="admin"?"应急密码由部署环境管理。连续失败 5 次将锁定 15 分钟。":"请通过账号签发方管理认证方式。"}</p>}
            <h3>当前有效项目权限</h3>
            {identity.projects.filter(p=>p.enabled).map(p=><p key={p.id}>{p.title} · {p.name}<br/>{p.permissions.map(x=><Tag key={x}>{x}</Tag>)}</p>)}
          </>},
          {key:"devices",label:"在线设备",children:detail.isError||!devices?wait:<>
            <p>每个标签页有独立的控制台会话。下线后会话立即失效，统一登录状态由身份服务管理。</p>
            <Popconfirm title="撤销本工作区的其他所有会话？" onConfirm={()=>change("/terminate",{others:true})}>
              <Button danger disabled={busy||devices.length<2}>退出其他设备</Button>
            </Popconfirm>
            <List dataSource={devices} renderItem={d=><List.Item>
              <div><strong>{device(d)}</strong><br/>最近活动 · {date(d.last_seen)}<br/>登录 · {date(d.issued_at)}<br/>到期 · {date(d.expires_at)}</div>
              {d.current_session?<Tag color="green">当前会话</Tag>:<Popconfirm title="确认下线此会话？" onConfirm={()=>change("/terminate",{id:d.id})}>
                <Button danger disabled={busy}>下线</Button></Popconfirm>}
            </List.Item>}/>
          </>},
          {key:"events",label:"登录日志",children:detail.isError||!detail.data?.events?wait:<History events={detail.data.events}/>},
          ...(identity.platform?[{key:"audit",label:"全站审计",children:audit.isError?
            <Button onClick={()=>audit.refetch()}>加载失败，重试</Button>:audit.data?<History events={audit.data}/>:<Spin/>}]:[]),
        ]}/>
      </>}
    </Drawer>
  </>
}
