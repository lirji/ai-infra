import React,{useEffect,useState} from "react";
import {createRoot} from "react-dom/client";
import {HashRouter} from "react-router-dom";
import {QueryClient,QueryClientProvider,useQuery} from "@tanstack/react-query";
import axios from "axios";
import {Alert,App,Button,ConfigProvider,Form,Input,Space,Spin} from "antd";
import zhCN from "antd/locale/zh_CN";
import {ArrowRight} from "lucide-react";
import {Enterprise} from "./Enterprise";
import type {Identity} from "./Tenancy";
import {brand,http,LoadingPage} from "./Shell";
import "./style.css";

const loadWorkspace=()=>import("./Workspace");
const Workspace=React.lazy(loadWorkspace);
const Selector=React.lazy(async()=>({default:(await import("./Tenancy")).ProjectSelector}));
const loadOperations=()=>import("./Operations")
const Operations=React.lazy(loadOperations)
const client = new QueryClient({
  defaultOptions: { queries: { retry: false, gcTime: 0, networkMode: "always" } },
});
// 标签页只保存与 HttpOnly 凭据配对的标识及上次项目，身份和授权必须重新查询。
const sessionKey="nexus.session"
const projectKey="nexus.project"
function restoreSession(){
  if(new URLSearchParams(location.search).has("state"))return ""
  const id=sessionStorage.getItem(sessionKey)||""
  return /^[a-f0-9]{48}$/.test(id)?"Nexus "+id:""
}
function Root() {
  const [initialIdentity,seed]=useState<Identity>()

  const [auth,setAuth]=useState(restoreSession)
  const [p,project]=useState(()=>Number(sessionStorage.getItem(projectKey))||1)
  const [busy, loading] = useState(false),
    [error, report] = useState("");
  const [paused,pause]=useState(false)
  function logout(){
    pause(true)
    history.replaceState(null,"","/?signedOut=1")
    const previous=auth
    sessionStorage.removeItem(sessionKey)
    sessionStorage.removeItem(projectKey)
    client.clear()
    seed(undefined)
    setAuth("")
    if(previous)void http.delete("/admin/v1/session",{headers:{Authorization:previous}})
      .catch(e=>{if(e.response?.status!==401)report("本页已退出，服务端会话撤销未确认")})
  }
  const membership=useQuery({
    queryKey:["identity",auth],enabled:!!auth,
    // 首次登录刚获取过相同身份。刷新后内存种子消失，必须重新核验。
    initialData:auth?initialIdentity:undefined,staleTime:5000,refetchOnMount:false,
    retryDelay:500,
    retry:(attempt,e)=>attempt<1&&axios.isAxiosError(e)&&![401,403].includes(e.response?.status||0),
    refetchInterval:8000,
    queryFn:async({signal})=>(await http.get<Identity>("/admin/v1/tenancy",{headers:{Authorization:auth},signal})).data
  })
  const current=membership.data
  const available=current?.projects.filter(x=>x.enabled)||[]
  const scope=available.find(x=>x.id===p)
  const denied=axios.isAxiosError(membership.error)&&[401,403].includes(membership.error.response?.status||0)
  useEffect(()=>{
    if(auth&&(denied||(current&&!scope))){
      logout()
      report("授权已失效，请重新登录")
    }
  },[auth,denied,current,scope])
  async function accept(token:string){
      // 主页组件下载与认证并行，不提前访问受保护的数据。
      void loadWorkspace().catch(()=>{})
      if(["","#","#/"].includes(location.hash))void loadOperations().catch(()=>{})
      const {data:{id,identity}}=await http.post<{id:string;identity?:Identity}>(
        "/admin/v1/session?bootstrap=true",null,{headers:{Authorization:token}})
      if(!/^[a-f0-9]{48}$/.test(id))throw Error("会话创建失败")
      const headers={Authorization:"Nexus "+id}
      // 旧控制面忽略 bootstrap 时只用新会话查询权限，不重复发送密码或企业令牌。
      let data:Identity
      try{
        data=identity??(await http.get<Identity>("/admin/v1/tenancy",{headers})).data
      }catch(error){
        await http.delete("/admin/v1/session",{headers}).catch(()=>{})
        throw error
      }
      const first=data.projects.find(x=>x.enabled)
      if(!first){
        await http.delete("/admin/v1/session",{headers}).catch(()=>{})
        report("当前账号没有有效项目授权")
        return
      }
      history.replaceState(null,"","/"+location.hash)
      sessionStorage.setItem(sessionKey,id)
      sessionStorage.setItem(projectKey,String(first.id))
      seed(data)
      project(first.id)
      setAuth("Nexus "+id)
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
          : axios.isAxiosError(e)&&e.response?.status===403 ? "当前账号没有有效项目授权" : "登录失败，请检查管理服务",
      );
    } finally {
      loading(false);
    }
  }
  if (!auth)
    return (
      <main className="login">
        <section>
          {brand}
          <Enterprise {...{accept,error,paused}} localForm={emergency => (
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
    <Alert type="warning" message="暂时无法验证登录状态，正在自动重试"/>
    <Space><Button onClick={()=>membership.refetch()} loading={membership.isFetching}>重试</Button>
      <Button onClick={logout}>退出登录</Button></Space>
  </section></main>
  if(!current||!scope||denied)return <LoadingPage label="正在验证登录状态" logout={logout}/>
  const selector=<React.Suspense fallback={<Spin/>}>
    <Selector identity={current} scope={scope} auth={auth} refresh={membership.refetch}
      select={id=>{client.removeQueries({predicate:q=>q.queryKey[0]!=="identity"});window.location.hash="#/";sessionStorage.setItem(projectKey,String(id));project(id)}}/>
  </React.Suspense>
  const key=p+"/"+scope.role+"/"+scope.permissions.slice().sort().join(",")
  if(!scope.permissions.includes("WORKSPACE"))return <article key={key}>
    <Space wrap>{selector}<Button onClick={logout}>退出登录</Button></Space>
    <React.Suspense fallback={<Spin/>}>{["MONITOR","BILLING"].filter(x=>scope.permissions.includes(x)).map(x=><Operations key={x} auth={auth} base={"/admin/v1/projects/"+p} path={x==="BILLING"?"/billing":"/"} restricted/>)}</React.Suspense>
  </article>
  return <React.Suspense fallback={<LoadingPage label="正在加载控制台" logout={logout}/>}><Workspace key={key} {...{auth,p,selector,scope,logout}} platform={current.platform} login={current.login}/></React.Suspense>
}
createRoot(document.getElementById("root")!).render(
  <ConfigProvider
    locale={zhCN}
    theme={{
      token: { colorPrimary: "#2856d8", borderRadius: 8, controlHeight: 36 },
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
