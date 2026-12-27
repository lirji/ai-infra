import React,{useEffect,useRef,useState,useSyncExternalStore} from "react";
import {createRoot} from "react-dom/client";
import {HashRouter,useLocation} from "react-router-dom";
import {QueryClient,QueryClientProvider,useQuery} from "@tanstack/react-query";
import axios from "axios";
import {Alert,App,Button,ConfigProvider,Form,Input,Space,Spin} from "antd";
import zhCN from "antd/locale/zh_CN";
import {ArrowRight} from "lucide-react";
import {Enterprise} from "./Enterprise";
import {beginExit,clearConsole,consoleHome,dockerEntry,endCasdoor,exitVersion,pending,revoke,sharedSession,staleSession,watchExit,type Method} from "./SignOut";
import {newPollScope,pollPermissions,type SessionPoller} from "./SessionPolling";
import type {Identity} from "./Tenancy";
import {brand,http,LoadingPage} from "./Shell";
import "./style.css";

const loadWorkspace=()=>import("./Workspace");
const Workspace=React.lazy(loadWorkspace);
const loadAccount=()=>import("./Account")
const Account=React.lazy(loadAccount)
const loadHome=()=>import("./HomeHealth")
const HomeHealth=React.lazy(loadHome)
function preloadRoute(){
  // 刷新与新登录共用模块预加载。不提前发送任何含身份的业务请求。
  void loadWorkspace().catch(()=>{})
  void loadAccount().catch(()=>{})
  if(["","#","#/"].includes(location.hash))void loadHome().catch(()=>{})
}
const Selector=React.lazy(async()=>({default:(await import("./Tenancy")).ProjectSelector}));
const loadOperations=()=>import("./Operations")
const Operations=React.lazy(loadOperations)
const newClient = () => new QueryClient({
  defaultOptions: { queries: { retry: false, gcTime: 0, networkMode: "always" } },
});
const client=newClient()
// 权限降级时隔离旧请求与新视图，旧响应即使迟到也不能写入新权限下的查询缓存。
function ScopedQueries({children}:{children:React.ReactNode}){
  const [cache]=useState(newClient)
  useEffect(()=>()=>cache.clear(),[cache])
  return <QueryClientProvider client={cache}>{children}</QueryClientProvider>
}
// 标签页保存与 HttpOnly 凭据配对的标识、项目和退出联动信息，身份和授权必须重新查询。
const sessionKey="nexus.session"
const projectKey="nexus.project"
const revokeKey="nexus.revoking"
const returnKey="nexus.return"
const expiryKey="nexus.expires"
function outstanding(){
  const id=sessionStorage.getItem(revokeKey)||""
  return /^[a-f0-9]{48}$/.test(id)?"Nexus "+id:""
}
function restoreSession(){
  // 崩溃恢复可能同时留下登录和撤销标识。只保留撤销依据，禁止恢复旧页面与项目。
  const revoking=outstanding()
  if(revoking){
    clearConsole()
    sessionStorage.setItem(revokeKey,revoking.slice(6))
    history.replaceState(null,"","/?signedOut=1")
    return ""
  }
  if(new URLSearchParams(location.search).has("state"))return ""
  const id=sessionStorage.getItem(sessionKey)||""
  if(id && staleSession(exitVersion())){
    clearConsole()
    history.replaceState(null,"","/?signedOut=1")
    if(/^[a-f0-9]{48}$/.test(id))sessionStorage.setItem(revokeKey,id)
    return ""
  }
  if(!/^[a-f0-9]{48}$/.test(id))return ""
  preloadRoute()
  if(!sessionStorage.getItem("nexus.poll"))newPollScope()
  return "Nexus "+id
}
function Root() {
  const [initialIdentity,seed]=useState<Identity>()

  const [auth,setAuth]=useState(restoreSession)
  const [selected,project]=useState(()=>Number(sessionStorage.getItem(projectKey))||1)
  // 业务深链只在本次用量查询中选择项目，不覆写原工作区或跳过权限复核。
  const route=useLocation()
  const target=route.pathname==="/usage"?new URLSearchParams(route.search).get("project"):null
  const p=target&&/^[1-9][0-9]{0,8}$/.test(target)?Number(target):selected
  const [busy, loading] = useState(false),
    [error, report] = useState("");
  const [paused,pause]=useState(false)
  const version=useSyncExternalStore(watchExit,exitVersion)
  const stale=!!auth && staleSession(version)
  const exiting=useRef(false)
  const poller=useRef<SessionPoller|undefined>(undefined)
  const [leaving,leave]=useState(false)
  const [retryAuth,retry]=useState(outstanding)
  const [expires,expire]=useState(()=>Number(sessionStorage.getItem(expiryKey)))
  const [warning,warn]=useState(false)
  function expiration(value?:string){
    if(!value || !Number.isFinite(Date.parse(value)))return
    sessionStorage.setItem(expiryKey,String(Date.parse(value)))
    expire(Date.parse(value))
  }
  const emergency=new URLSearchParams(location.search).get("emergency")==="1"

  // 仅在服务端确认撤销或已失效时清除重试依据。刷新后也只能恢复这次清理。
  async function revokeLocal(previous:string){
    sessionStorage.setItem(revokeKey,previous.slice(6))
    try{
      await revoke(previous)
      sessionStorage.removeItem(revokeKey)
      return true
    }catch{
      return false
    }
  }
  // 先卸载受保护的界面，等待两端都确认后才允许再次登录。刷新时仅恢复撤销任务，绝不把待撤销标识恢复为登录态。
  async function finish(previous:string, ticket:string){
    if(exiting.current)return
    exiting.current=true
    pause(true)
    history.replaceState(null,"","/?signedOut=1")
    leave(true)
    report("")
    let centralFailure=false
    const localFailure=!!previous && !await revokeLocal(previous)
    if(ticket)try{await endCasdoor(ticket)}catch{centralFailure=true}
    retry(localFailure?previous:"")
    if(localFailure||centralFailure)
      report([localFailure?"控制台会话撤销未确认":"",centralFailure?"Casdoor 退出未确认":""].filter(Boolean).join("，"))
    exiting.current=false
    leave(false)
  }

  useEffect(()=>{
    if(auth||leaving||(!retryAuth&&!pending(version))||(emergency&&!retryAuth))return
    const resume=()=>void finish(retryAuth,pending(version)?version:"")
    const timer=window.setTimeout(resume,15000)
    window.addEventListener("online",resume)
    return ()=>{clearTimeout(timer);window.removeEventListener("online",resume)}
  },[auth,leaving,retryAuth,version,emergency])

  function leaveSession(explicit:boolean,renew=false){
    if(exiting.current)return
    if(explicit||renew)poller.current?.exit()
    poller.current?.stop()
    const shared=explicit && sharedSession() && !staleSession(exitVersion())
    const route=/^#\/[a-z0-9-]*$/i.test(location.hash)?location.hash:"#/"
    const method=sessionStorage.getItem("nexus.method")
    clearConsole()
    if(renew)sessionStorage.setItem(returnKey,JSON.stringify({p,route,method}))
    warn(false)
    expire(0)
    client.clear()
    seed(undefined)
    project(1)
    setWaitingUntil(0)
    setAuth("")
    void finish(auth,shared?beginExit():"").then(()=>{
      if(renew&&!outstanding())location.replace(method==="local"&&current?.platform?"/?emergency=1":"/")
    })
  }

  const logout=()=>leaveSession(true)
  function switchAccount(){
    clearConsole()
    void finish("",beginExit())
  }

  // 从浏览器前进后退缓存恢复时，拒绝直接显示旧的 React 树。
  useEffect(()=>{
    if(!auth)return
    function hide(event:PageTransitionEvent){if(event.persisted)document.body.hidden=true}
    function restore(event:PageTransitionEvent){if(event.persisted)location.reload()}
    window.addEventListener("pagehide",hide)
    window.addEventListener("pageshow",restore)
    return ()=>{
      window.removeEventListener("pagehide",hide)
      window.removeEventListener("pageshow",restore)
    }
  },[auth])
  // 等待期只属于本次登录。聚焦、权限通知和手动复核也走同一个请求入口。
  const backoff=React.useMemo(()=>({until:0}),[auth])
  const [waitingUntil,setWaitingUntil]=useState(0)
  useEffect(()=>{
    if(!waitingUntil)return
    const timer=window.setTimeout(()=>setWaitingUntil(0),Math.max(0,waitingUntil-performance.now()))
    return ()=>window.clearTimeout(timer)
  },[waitingUntil])
  const membership=useQuery({
    queryKey:["identity",auth],enabled:!!auth&&!stale,
    // 首次登录刚获取过相同身份。刷新后内存种子消失，必须重新核验。
    initialData:auth?initialIdentity:undefined,staleTime:5000,refetchOnMount:false,refetchOnWindowFocus:false,
    // 仅无退避指令的短暂故障允许一次带抖动的快速恢复。后续由常规轮询接管。
    retryDelay:()=>1000+Math.random()*500,
    retry:(attempt,e)=>attempt===0&&axios.isAxiosError(e)&&!axios.isCancel(e)
      &&[0,502,503,504].includes(e.response?.status??0),
    queryFn:async({signal})=>{
      if(performance.now()<backoff.until)throw Error("等待身份服务恢复")
      const response=await http.get<Identity>("/admin/v1/tenancy",{headers:{Authorization:auth},signal}).catch(error=>{
        if(!signal.aborted&&axios.isAxiosError(error)){
          const status=error.response?.status
          if(status===401||status===403)poller.current?.changed()
          if(status===429||status===503){
            const raw=error.response?.headers["retry-after"]
            const seconds=typeof raw==="string"&&/^[1-9]\d{0,4}$/.test(raw)?Number(raw):0
            if(seconds||status===429){
              backoff.until=performance.now()+1000*(seconds||1)
              setWaitingUntil(backoff.until)
              throw Error("等待身份服务恢复")
            }
          }
        }
        throw error
      })
      if(!signal.aborted){
        expiration(response.headers["x-nexus-expires"])
        // 收到的提示不能替换本页权限。实际发生变更时，让复制页各自重新核验。
        const previous=client.getQueryData<Identity>(["identity",auth])
        if(previous && JSON.stringify(previous)!==JSON.stringify(response.data))poller.current?.changed()
      }
      return response.data
    }
  })
  useEffect(()=>{
    if(!auth||stale)return
    const queryKey=["identity",auth]
    const refresh=()=>client.refetchQueries({queryKey,exact:true,type:"active"},{cancelRefetch:false})
    const verifiedAt=()=>{
      const state=client.getQueryState(queryKey)
      return state?.status==="success"?state.dataUpdatedAt:0
    }
    // 统一处理窗口聚焦和标签页恢复，避免与查询库的可见性回调重复请求。
    const cancel=()=>{void client.cancelQueries({queryKey,exact:true},{silent:true})}
    const watch=pollPermissions(refresh,cancel,verifiedAt,()=>leaveSession(false))
    poller.current=watch
    let channel:BroadcastChannel|undefined
    try{
      channel=new BroadcastChannel("nexus.permissions")
      channel.onmessage=e=>{if(e.data==="refresh")watch.recheck()}
    }catch{ /* 旧浏览器由聚焦和定时复核覆盖 */ }
    // 业务接口拒绝时提前复核身份，不自动重试原操作。排除身份接口自身，合并并发拒绝。
    let last=-Infinity
    function denied(error:unknown){
      if(axios.isAxiosError(error)&&[401,403].includes(error.response?.status||0)
        &&error.config?.headers.Authorization===auth&&error.config.url!=="/admin/v1/tenancy"
        &&(performance.now()-last>1000||client.isFetching({queryKey,exact:true})>0)){
        last=performance.now()
        watch.recheck()
      }
      return Promise.reject(error)
    }
    const remove=[http,axios].map(api=>{
      const id=api.interceptors.response.use(undefined,denied)
      return ()=>api.interceptors.response.eject(id)
    })
    return ()=>{watch.stop();poller.current=undefined;channel?.close();remove.forEach(fn=>fn())}
  },[auth,stale])
  const current=membership.data
  const available=current?.projects.filter(x=>x.enabled)||[]
  const scope=available.find(x=>x.id===p)
  const denied=axios.isAxiosError(membership.error)&&[401,403].includes(membership.error.response?.status||0)
  function selectProject(id:number){
    window.location.hash="#/"
    sessionStorage.setItem(projectKey,String(id))
    project(id)
  }
  useEffect(()=>{
    if(!auth||!expires||stale)return
    const check=()=>{
      const left=expires-Date.now()
      if(left<=0)leaveSession(false,true)
      else if(left<=120000)warn(true)
    }
    check()
    const timer=window.setInterval(check,1000)
    return ()=>clearInterval(timer)
  },[auth,expires,stale,p,current])
  useEffect(()=>{
    if(stale)leaveSession(false)
    else if(auth&&!denied&&current&&target&&available.length)return
    else if(auth&&!denied&&current&&!scope&&available.length)selectProject(available[0].id)
    else if(auth&&(denied||(current&&!scope))){
      leaveSession(false)
      report("授权已失效，请重新登录")
    }
  },[auth,denied,current,scope,stale,target])
  async function accept(token:string,method:Method="local"){
      const started=exitVersion()
      if(method==="casdoor"&&pending(started))throw Error()
      // 主页组件下载与认证并行，不提前访问受保护的数据。
      preloadRoute()
      const {data:{id,identity,expiresAt}}=await http.post<{id:string;identity?:Identity;expiresAt?:string}>(
        "/admin/v1/session?bootstrap=true",null,{headers:{Authorization:token}})
      if(!/^[a-f0-9]{48}$/.test(id))throw Error("会话创建失败")
      // 签发与进入工作区之间可能断网或刷新。此时只能接续撤销，不能把未核实的会话恢复为登录态。
      sessionStorage.setItem(revokeKey,id)
      const headers={Authorization:"Nexus "+id}
      let accepted=false
      try {
        // 旧控制面忽略 bootstrap 时只用新会话查询权限，不重复发送密码或企业令牌。
        const data=identity??(await http.get<Identity>("/admin/v1/tenancy",{headers})).data
        let back
        try{back=JSON.parse(sessionStorage.getItem(returnKey)||"null")}catch{}
        const previous=back?.method===method&&data.projects.find(x=>x.enabled&&x.id===back.p)
        const first=previous||data.projects.find(x=>x.enabled)
        if(!first){
          report("当前账号没有有效项目授权")
          return
        }
        // 退出期间迟到的登录响应不得把旧身份写回浏览器。
        if(method==="casdoor"&&started!==exitVersion()){
          throw Error()
        }
        const route=previous&&/^#\/[a-z0-9-]*$/i.test(back.route)?back.route:location.hash
        history.replaceState(null,"",consoleHome+route)
        // replaceState 不会主动通知 HashRouter，重新认证后同步路由和地址栏。
        window.dispatchEvent(new PopStateEvent("popstate"))
        sessionStorage.removeItem(returnKey)
        expiration(expiresAt)
        sessionStorage.setItem("nexus.method",method)
        if(method==="casdoor")sessionStorage.setItem("nexus.exit",started)
        newPollScope()
        sessionStorage.setItem(sessionKey,id)
        sessionStorage.setItem(projectKey,String(first.id))
        seed(data)
        project(first.id)
        setAuth("Nexus "+id)
        sessionStorage.removeItem(revokeKey)
        accepted=true
      } finally {
        if(!accepted){
          clearConsole()
          client.clear()
          if(!await revokeLocal(headers.Authorization))retry(headers.Authorization)
        }
      }
  }
  async function login(v: { user: string; password: string }) {
    loading(true);
    report("");
    try {
      const token="Basic "+btoa(v.user.trim()+":"+v.password)
      await accept(token)
    } catch (e) {
      report(
        axios.isAxiosError(e) && e.response?.status === 401
          ? "账号或密码错误"
          : axios.isAxiosError(e)&&e.response?.status===429 ? "登录尝试过多或会话已满，请稍后重试"
          : axios.isAxiosError(e)&&e.response?.status===403 ? "当前账号没有有效项目授权" : "登录失败，请检查管理服务",
      );
    } finally {
      loading(false);
    }
  }
  if(leaving||stale)return <main className="center" role="status"><Spin/> 正在退出登录…</main>
  if(!auth&&((!emergency&&pending(version))||retryAuth))return <main className="login"><section>
    {brand}
    <h1>退出尚未完成</h1>
    <Alert type="warning" message={error||(retryAuth?"控制台会话撤销未确认":"Casdoor 退出未确认")} description="已清除本页数据。请重试退出，确认后再切换账号。"/>
    <Button block type="primary" size="large" onClick={()=>finish(retryAuth,pending(version)?version:"")}>重试退出</Button>
    {!retryAuth&&<small><a href="/?emergency=1">应急管理员登录</a></small>}
  </section></main>
  if (!auth)
    return (
      <main className="login">
        <section>
          {brand}
          <Enterprise {...{accept,error,paused,switchAccount}} localForm={emergency => (
          <Form
            layout="vertical"
            initialValues={{ user: "admin" }}
            onFinish={login}
          >
            <Form.Item name="user" label="本地账号">
              <Input readOnly={emergency} autoComplete="username" />
            </Form.Item>
            <Form.Item
              name="password"
              label="密码"
              rules={[{ required: true, message: "请输入本地密码" }]}
            >
              <Input.Password autoComplete="current-password" />
            </Form.Item>
            {error && <Alert type="error" message={error} />}
            <Button
              block
              type="primary"
              size="large"
              loading={busy}
              htmlType="submit"
            >
              登录 <ArrowRight size={16} />
            </Button>
          </Form>
          )}/>
        </section>
      </main>
    );
  if(membership.isError&&!denied)return <main className="login"><section>
    <Alert type="warning" message="暂时无法验证登录状态"
      description={waitingUntil?"服务繁忙，等待结束后将自动重试。你也可以退出登录。":"系统会自动重试，也可以手动重试。"}/>
    <Space><Button disabled={!!waitingUntil} onClick={()=>membership.refetch()} loading={membership.isFetching}>重试</Button>
      <Button onClick={logout}>退出登录</Button></Space>
  </section></main>
  if(current&&!denied&&target&&(!scope?.permissions.includes("WORKSPACE")||String(p)!==target))
    return <main className="login"><section><Alert type="warning" message="当前账号无权查看该项目的推理记录"/>
      <Space><Button onClick={()=>selectProject(selected)}>返回工作区</Button><Button onClick={logout}>退出登录</Button></Space></section></main>
  if(!current||!scope||denied)return <LoadingPage label="正在验证登录状态" logout={logout}/>
  const selector=<React.Suspense fallback={<Spin/>}>
    <Selector identity={current} scope={scope} auth={auth} refresh={membership.refetch}
      select={selectProject}/>
    <Account auth={auth} identity={current} warning={warning} renew={()=>leaveSession(false,true)}/>
  </React.Suspense>
  const key=p+"/"+current.platform+"/"+scope.role+"/"+scope.permissions.slice().sort().join(",")
  if(!scope.permissions.includes("WORKSPACE"))return <ScopedQueries key={key}><article>
    <Space wrap>{selector}<Button onClick={logout}>退出登录</Button></Space>
    <React.Suspense fallback={<Spin/>}>{["MONITOR","BILLING"].filter(x=>scope.permissions.includes(x)).map(x=>x==="MONITOR"?<HomeHealth key={x} auth={auth} base={"/admin/v1/projects/"+p}/>:<Operations key={x} auth={auth} base={"/admin/v1/projects/"+p} path="/billing" restricted/>)}</React.Suspense>
  </article></ScopedQueries>
  return <ScopedQueries key={key}><React.Suspense fallback={<LoadingPage label="正在加载控制台" logout={logout}/>}><Workspace refreshIdentity={membership.refetch} key={key} {...{auth,p,selector,scope,logout}} platform={current.platform} login={current.login}/></React.Suspense></ScopedQueries>
}
// 旧书签默认去原生主站。回调、撤销和显式运维入口留在原域，绝不跨端转发查询、票据或任意片段。
const entry=new URLSearchParams(location.search)
const localFlow=entry.get("standby")==="1"||entry.get("emergency")==="1"||entry.has("signedOut")
  || (entry.has("state")&&(entry.has("code")||entry.has("error")))||!!outstanding()
if(dockerEntry&&!localFlow){
  const route=/^#\/[a-z0-9-]*$/i.test(location.hash)?location.hash:"#/"
  location.replace("http://127.0.0.1:19104/"+route)
}else createRoot(document.getElementById("root")!).render(
  <ConfigProvider
    locale={zhCN}
    theme={{
      token: {
        colorPrimary:"#006c58",colorLink:"#006c58",colorInfo:"#006c58",
        colorText:"#152b29",colorTextSecondary:"#536967",colorBorder:"#ccd8d5",
        colorBorderSecondary:"#e1e8e6",colorBgLayout:"#f3f6f5",
        fontFamily:'Inter, -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif',
        borderRadius:8,controlHeight:38,
      },
      components:{
        Button:{primaryShadow:"none",defaultShadow:"none",fontWeight:550},
        Table:{headerBg:"#f1f5f4",headerColor:"#425c58",headerSplitColor:"transparent",
          rowHoverBg:"#f0faf6",rowExpandedBg:"#f5faf8",cellPaddingBlockMD:14},
        Modal:{titleFontSize:19},Tag:{defaultBg:"#f2f6f5"},
      },
    }}
  >
    <QueryClientProvider client={client}>
      <HashRouter>
        <App>
          <Root />
        </App>
      </HashRouter>
    </QueryClientProvider>
  </ConfigProvider>,
);
