import { localEndpoint } from "./endpoints";
import {Enterprise} from "./Enterprise"
import {TenantPanel,type Identity,type Scope} from "./Tenancy"
import {SessionPanel} from "./Workbench"

import sqlProfile from "./sql-profile.json";
import {Platform,platformTabs} from "./Platform";
import { Batch, reason } from "./Batch";

import { ChartNoAxesCombined, Wallet, ListChecks } from "lucide-react";

import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, NavLink, useLocation } from "react-router-dom";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import axios from "axios";
import {
  Alert,
  App,
  Button,
  Checkbox,
  Segmented,
  Space,
  ConfigProvider,
  Form,
  Input,
  Modal,
  Pagination,
  Popconfirm,
  Select,
  Spin,
  Table,
  Tag,
  Typography,
} from "antd";
import zhCN from "antd/locale/zh_CN";
import {
  Activity,
  Boxes,
  KeyRound,
  Terminal,
  Layers,
  LogOut,
  RefreshCw,
  ArrowUpRight,
  ArrowRight,
  Plus,
  Send,
  Command,
} from "lucide-react";
import "./style.css";

type Model = { id: string; model: string; provider: string; created: string };
type Route = Model & {
  revision: number;
  percent: number;
  baseline: number | null;
  stable: string | null;
  stable_id: string | null;
  automatic: boolean;
  window?: {samples: number; failures: number}; recovery?:{required:number;threshold:number};
};
type Credential = {
  replaced_by?: string;
  prior_expiry?: string;
  id: string;
  label: string;
  active: boolean;
  expires: string;
  revoked: boolean;
  issued_by?: string;
};
type Usage = {
  trace_id: string | null;
  strategy: string | null;
  replica: number | null;
  upstream_status: number | null;
  queue_ms: number | null;
  admission_ms: number | null;
  header_ms: number | null;
  matches?: number;
  id: string;
  created: string;
  model: string;
  input_tokens: number | null;
  output_tokens: number | null;
  cached_tokens: number | null;
  estimated_usd: number | null;
  first_ms: number | null;
  duration_ms: number;
  outcome: string;
  revision: number;
};
type Data = {
  live: boolean;
  enabled: string;
  projects: { name: string; id: number }[];
  history: Route[];
  models: Model[];
  keys: Credential[];
  usage: Usage[];
  policy: { ack: number; version: number; seen: string };
  totals: {
    requests: number;
    openai_requests: number;
    priced_requests: number;
    priced_input: number | null;
    cached_tokens: number | null;
    estimated_usd: number | null;
    tokens: number;
    success: number;
    unknown: number;
    ttft: number | null;
  };
};
import {centers,studioTabs,evolutionTabs,visible} from "./Catalog";
const Insights=React.lazy(async()=>({default:(await import("./Insights")).Insights}))
const Fleet=React.lazy(async()=>({default:(await import("./Fleet")).Fleet}))
const AssistantTools=React.lazy(async()=>({default:(await import("./AssistantTools")).AssistantTools}))
const Evolution=React.lazy(()=>import("./Evolution"))
const Studio=React.lazy(()=>import("./Studio"))
const loadOperations=()=>import("./Operations")
const Operations=React.lazy(loadOperations)
const privateOps=["/billing","/incidents","/access"]
const tabs = [
  ["/", "运行概览", Activity],
  ["/models", "模型发布", Boxes],
  ["/keys", "访问密钥", KeyRound],
  ["/chat", "在线调试", Terminal],
  ["/usage", "请求记录", Layers],
  ["/fleet", "流量管理", Activity],
  ["/lab", "性能实验", Boxes],
  ["/cluster", "算力中心", Layers],
  ["/health", "服务目标", ChartNoAxesCombined],
  ["/cost", "成本分析", Wallet],
  ["/eval", "模型评测", ListChecks],
  ...platformTabs,
  ...studioTabs,
  ...evolutionTabs,
  ["/billing","费用对账",Wallet],
  ["/incidents","告警处置",Activity],
  ["/access","组织与审计",KeyRound],
] as const;
const client = new QueryClient({
  defaultOptions: { queries: { retry: false, gcTime: 0, networkMode: "always" } },
});
const http = axios.create({ timeout: 6000, headers: { "X-Nexus": "console" } });
const stamp = (s: string) =>
  new Date(s).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
  });
const usd = (n: number | null) => n == null ? "—" : "$" + n.toFixed(9);
const num = (n: number | null) => (n == null ? "—" : n.toLocaleString("zh-CN"));
const brand = (
  <div className="brand">
    <span>
      <Command size={23} />
    </span>
    NexusAI
  </div>
);
// 标签页只保存与 HttpOnly 凭据配对的标识及上次项目，身份和授权必须重新查询。
const sessionKey="nexus.session"
const projectKey="nexus.project"
function restoreSession(){
  if(new URLSearchParams(location.search).has("state"))return ""
  const id=sessionStorage.getItem(sessionKey)||""
  return /^[a-f0-9]{48}$/.test(id)?"Nexus "+id:""
}
// 网络中断或组件下载异常时，始终提供可操作的返回路径。
function LoadingPage({label,logout}:{label:string;logout:()=>void}){
  const [slow,setSlow]=useState(false)
  useEffect(()=>{
    const timer=window.setTimeout(()=>setSlow(true),3000)
    return ()=>clearTimeout(timer)
  },[])
  return <main className="center"><Space direction="vertical" align="center" size="middle" role="status">
    {slow?<Alert type="warning" message={label+"耗时较长"} description="服务响应较慢，可继续等待或重新加载。"/>:<><Spin/> {label}…</>}
    {slow&&<Space><Button type="primary" onClick={()=>location.reload()}>重新加载</Button><Button onClick={logout}>退出登录</Button></Space>}
  </Space></main>
}
function Root() {
  const [initialIdentity,seed]=useState<Identity>()

  const [auth,setAuth]=useState(restoreSession)
  const [p,project]=useState(()=>Number(sessionStorage.getItem(projectKey))||1)
  const [busy, loading] = useState(false),
    [error, report] = useState("");
  function logout(){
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
          <h1>登录推理控制台</h1>
          <p>管理模型发布、访问凭证与请求用量</p>
          <Form
            layout="vertical"
            initialValues={{ user: "admin" }}
            onFinish={login}
          >
            <Form.Item name="user" label="本地账号">
              <Input autoComplete="username" />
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
          <Enterprise accept={accept}/>
          <small>租户账号请使用管理员分配的凭证</small>
        </section>
      </main>
    );
  if(membership.isError&&!denied)return <main className="login"><section>
    <Alert type="warning" message="暂时无法验证登录状态，正在自动重试"/>
    <Space><Button onClick={()=>membership.refetch()} loading={membership.isFetching}>重试</Button>
      <Button onClick={logout}>退出登录</Button></Space>
  </section></main>
  if(!current||!scope||denied)return <LoadingPage label="正在验证登录状态" logout={logout}/>
  const selector=<>
    <Select aria-label="切换项目" value={p} style={{width:185}}
      onChange={id=>{client.removeQueries({predicate:q=>q.queryKey[0]!=="identity"});window.location.hash="#/";sessionStorage.setItem(projectKey,String(id));project(id)}}
      options={available.map(x=>({value:x.id,label:x.title+" / "+x.name+" · #"+x.id}))}/>
    <TenantPanel identity={current} scope={scope} auth={auth} refresh={membership.refetch}/>
  </>
  const key=p+"/"+scope.role+"/"+scope.permissions.slice().sort().join(",")
  if(!scope.permissions.includes("WORKSPACE"))return <article key={key}>
    <Space wrap>{selector}<Button onClick={logout}>退出登录</Button></Space>
    <React.Suspense fallback={<Spin/>}>{["MONITOR","BILLING"].filter(x=>scope.permissions.includes(x)).map(x=><Operations key={x} auth={auth} base={"/admin/v1/projects/"+p} path={x==="BILLING"?"/billing":"/"} restricted/>)}</React.Suspense>
  </article>
  return <Workspace key={key} {...{auth,p,selector,scope,logout}} platform={current.platform} login={current.login}/>
}
function Workspace({auth,p,selector,scope,platform,login,logout}:{
  auth:string;p:number;selector:React.ReactNode;scope:Scope;platform:boolean;login:string;logout:()=>void
}) {
  const canIssue=scope.permissions.includes("KEYS")
  const canRelease=scope.permissions.includes("RELEASE")
  const allowed=(to:string)=>to==="/billing"?scope.permissions.includes("BILLING"):platform
  const path = useLocation().pathname;
  const [expanded,expand]=useState(false)
  useEffect(()=>{
    expand(false)
    const frame=requestAnimationFrame(()=>{
      const active=document.querySelector<HTMLElement>("nav a.active")
      if(active&&window.innerWidth>900)active.scrollIntoView({block:"nearest"})
      if(active&&window.innerWidth<=900)active.parentElement?.scrollTo({left:Math.max(0,active.offsetLeft-window.innerWidth/3)})
    })
    return ()=>cancelAnimationFrame(frame)
  },[path])
  const [page, setPage] = useState(1),
    [busy, setBusy] = useState(false),
    [secret, show] = useState(""),
    [dialog, open] = useState("");
  const [handoff,chooseKey]=useState<Credential>();
  const [rollout, setRollout] = useState<{project:number;revision:number;target:string;percent:number} | null>(null);
  const [provider, setProvider] = useState("mock");
  const { message } = App.useApp();
  const base = "/admin/v1/projects/" + p;
  const headers = { Authorization: auth };
  const [filter, setFilter] = useState("");
  const search=useLocation().search;
  useEffect(()=>{
    const id=new URLSearchParams(search).get("trace")||"";
    setFilter(/^[0-9a-f-]{36}$/.test(id)?id:"");
    setPage(1);
  },[search,p,path]);
  const trace = path === "/usage" ? filter : "";
  const offset = path === "/usage" ? page - 1 : 0;
  const detailed = ["/", "/usage", "/keys", "/models"].includes(path);
  const q = useQuery({
    queryKey: ["project", p, offset, trace],
    queryFn: async ({ signal }) =>
      (
        await http.get<Data>(base, {
          headers,
          signal,
          params: { page: offset, trace: trace || undefined },
        })
      ).data,
    refetchInterval: detailed ? 10000 : 60000,
  });
  // 明细页沿用短周期刷新。其他路由只查策略，在策略更新时重新同步完整数据。
  const pulse = useQuery({
    queryKey: ["pulse", p],
    enabled: !!q.data && q.data.live,
    queryFn: async ({signal}) => (await http.get<{policy: Data["policy"]; billingActive:boolean}>(
      base + "/pulse", {headers, signal})).data,
    refetchInterval: detailed ? 15000 : 4000,
    retry: false,
  });
  const data = q.data;
  const refreshProject = q.refetch;
  useEffect(() => {
    if (data && pulse.data && pulse.data.policy.version > data.policy.version)
      void refreshProject();
  }, [pulse.data, data?.policy.version, refreshProject]);
  async function change(url: string, payload: object) {
    setBusy(true);
    try {
      const r = await http.post(base + url, payload, { headers });
      open("");
      setRollout(null);
      chooseKey(undefined);
      if (r.data.secret) show(r.data.secret);
      message.success("已保存，请查看网关同步状态");
      await q.refetch();
    } catch (e) {
      message.error(
        axios.isAxiosError(e) && e.response?.status === 409
          ? "记录重复或版本已变化，请刷新确认"
          : "操作失败，请检查权限和服务状态",
      );
      await q.refetch();
    } finally {
      setBusy(false);
    }
  }
  const denied=[q.error,pulse.error].some(e=>axios.isAxiosError(e)&&[401,403].includes(e.response?.status||0))
  if(denied||(!data&&q.isError))return <div className="center">
    <Alert type={denied?"error":"warning"}
      message={denied?"当前登录或项目授权已失效":"工作区数据暂时无法加载"}
      description={denied?"请重新登录或联系管理员确认项目权限。":"检查管理服务后重试，无需重新登录。"}
      action={<Space>
        {!denied&&<Button type="primary" loading={q.isFetching} onClick={()=>q.refetch()}>重试</Button>}
        <Button onClick={logout}>{denied?"重新登录":"退出登录"}</Button>
      </Space>}/>
  </div>
  if(!data)return <LoadingPage label="正在加载项目" logout={logout}/>
  const { totals: t, history, models, keys, usage } = data;
  const eligible=keys.filter(k=>k.active&&!k.replaced_by&&k.issued_by===login&&Date.parse(k.expires)>Date.now()+900000);
  const policy = pulse.data && !pulse.isError && pulse.dataUpdatedAt > q.dataUpdatedAt &&
    pulse.data.policy.version >= data.policy.version ? pulse.data.policy : data.policy;
  const active = history[0],
    fresh = Date.now() - Date.parse(policy.seen) < 15000,
    synced = fresh && policy.ack === policy.version;
  const status = synced ? "网关已同步" : fresh ? "策略同步中" : "网关未连接";
  const state: Record<string, string> = {
    SUCCEEDED: "成功",
    CANCELLED: "已取消",
    FAILED: "失败",
    UNKNOWN: "待核对",
  };
  const table = (rows: Usage[]) => (
    <Table
      size="middle"
      pagination={false}
      scroll={{ x: path === "/usage" ? 1050 : 780 }}
      rowKey="id"
      dataSource={rows}
      locale={{ emptyText: trace ? "本项目没有匹配的请求" : "暂无请求，前往在线调试发送第一条消息" }}
      columns={[
        { title: "接收时间 · 北京", dataIndex: "created", render: stamp },
        { title: "模型", dataIndex: "model" },
        { title: "版本", dataIndex: "revision", render: (v) => "v" + v },
        {
          title: "状态",
          dataIndex: "outcome",
          render: (v) => (
            <Tag
              bordered={false}
              color={
                v === "SUCCEEDED" ? "green" : v === "FAILED" ? "red" : "orange"
              }
            >
              {state[v]}
            </Tag>
          ),
        },
        { title: "输入", dataIndex: "input_tokens", render: num },
        { title: "输出", dataIndex: "output_tokens", render: num },
        ...(path === "/usage" ? [
          { title: "缓存输入", dataIndex: "cached_tokens", render: num },
          { title: "预估 USD", dataIndex: "estimated_usd", render: usd },
        ] : []),
        { title: "首字 ms", dataIndex: "first_ms", render: num },
        { title: "总耗时 ms", dataIndex: "duration_ms", render: num },
      ]}
      expandable={{
        expandedRowRender: (row) => (
          <div className="trace-detail">
            <div>请求编号　<Typography.Text copyable>{row.id}</Typography.Text></div>
            {row.trace_id && <>
              <div>链路编号　<Typography.Text copyable>{row.trace_id}</Typography.Text>
                {platform && <a target="_blank" rel="noreferrer" href={localEndpoint("15")+"/trace/"+row.trace_id}>　查看链路 ↗</a>}</div>
              <div>策略 {row.strategy}　{row.replica ? "mock-" + row.replica : row.model}　上游 HTTP {row.upstream_status ?? "—"}</div>
              {[["排队",row.queue_ms],["配额",row.admission_ms],["响应头",row.header_ms],["首字",row.first_ms],["总耗时",row.duration_ms]].map(([title,n])=>typeof n==="number"&&<div key={title} className="rank"><span>{title}</span><meter max={Math.max(1,row.duration_ms,n)} value={n}/>{n} ms</div>)}
              <div>排队 {num(row.queue_ms)} ms　配额检查 {num(row.admission_ms)} ms　等待响应头 {num(row.header_ms)} ms</div>
            </>}
          </div>
        ),
      }}
    />
  );
  const candidates = models.filter((m) => m.provider === active.provider && m.id !== active.id && m.model !== "gpt-4.1-nano");
  const rolloutEnabled = canRelease && ((!data.live && active.provider === "mock") || active.provider === data.enabled);
  const publish = (m: Model) => (
    <Popconfirm
      title={"将 nexus-chat 指向 " + m.model + "？"}
      description="将生成新的发布版本，已开始的请求不受影响。"
      onConfirm={() =>
        change("/revisions", {
          deployment: m.id,
          expected: active.revision,
          idem: crypto.randomUUID(),
        })
      }
    >
      <Button
        size="small"
        disabled={
          !canRelease || busy ||
          ((data.live || m.provider !== "mock") && m.provider !== data.enabled) ||
          m.model === "gpt-4.1-nano" || m.id === active.id
        }
      >
        {m.model === "gpt-4.1-nano" ? "历史模型" : active.id === m.id
          ? "当前版本"
          : (!data.live && m.provider === "mock") || m.provider === data.enabled
            ? "发布"
            : "需独立联调"}
      </Button>
    </Popconfirm>
  );
  return (
    <div className="shell">
      <aside>
        {brand}
        <div className="caption">推理平台</div>
        <button className="expandNav" aria-expanded={expanded} onClick={()=>expand(!expanded)}>{expanded?"收起":"全部功能"}</button>
        <nav className={expanded?"expanded":""}>
          {centers.map(([group,paths])=>{
            const entries=paths.flatMap(url=>tabs.filter(([to])=>to===url&&visible(to,platform,data.live,canIssue,allowed("/billing"),canRelease)))
            return entries.length?<React.Fragment key={group}>
              <span className="navGroup">{group}</span>
              {entries.map(([to,label,Icon])=><NavLink key={to} to={to}><Icon size={18}/>{label}</NavLink>)}
            </React.Fragment>:null
          })}
        </nav>
        <div className="bottom">
          <span>LOCAL · LAB</span>
          <Button type="text" onClick={logout} icon={<LogOut size={16} />}>
            退出登录
          </Button>
        </div>
      </aside>
      <main>
        <header>
          {selector}
          <div className="spacer" />
          <span className={synced ? "good" : "wait"}>●　{status}</span>
          <Button
            aria-label="刷新"
            onClick={() => q.refetch()}
            icon={<RefreshCw size={15} />}
          />
        </header>
        <article>
          {pulse.data?.billingActive === false && <Alert showIcon type="warning" message="当前为备用副本，付费推理与评测已暂停。"/>}
          <div className="title">
            <h1>{tabs.find((a) => a[0] === path)?.[1] || "运行概览"}</h1>
            {path === "/" && (
              <Button
                href="#/chat"
                type="primary"
                icon={<Terminal size={16} />}
              >
                在线调试
              </Button>
            )}
            {path === "/models" && canRelease && (!data.live || p!==2) && (
              <Button
                type="primary"
                onClick={() => {
                  setProvider(data.live ? "openai" : "mock");
                  open("model");
                }}
                icon={<Plus size={16} />}
              >
                登记模型
              </Button>
            )}
            {path === "/keys" && canIssue && (
              <Button
                type="primary"
                onClick={() => open("key")}
                icon={<Plus size={16} />}
              >
                创建密钥
              </Button>
            )}
          </div>
          {q.isError && (
            <Alert message="更新失败，正在显示上次结果" type="warning" />
          )}
          {evolutionTabs.some(t=>t[0]===path)&&(visible(path,platform,data.live,canIssue,allowed("/billing"),canRelease)?
            <React.Suspense fallback={<Spin/>}><Evolution key={base+path} path={path} base={base} auth={auth} live={data.live}/></React.Suspense>:
            <Alert type="warning" message="当前账号没有此页面的项目权限"/>)}
          {studioTabs.some(t=>t[0]===path)&&(visible(path,platform,data.live,canIssue,allowed("/billing"),canRelease)?
            <React.Suspense fallback={<Spin/>}><Studio key={base+path} path={path} base={base} auth={auth} project={data}/></React.Suspense>:
            <Alert type="warning" message="当前账号没有此页面的项目权限"/>)}
          {data.live && (["/","/nodes","/cache","/routing","/benchmark","/prompts"].includes(path)||privateOps.includes(path)&&allowed(path))&&<React.Suspense fallback={<Spin/>}><Operations key={base+path} base={base} auth={auth} path={path} admin={platform} restricted={!platform}/></React.Suspense>}
          {data.live && platformTabs.some(t=>t[0]===path) && <Platform key={base+path} base={base} auth={auth} path={path} version={policy.version}/>}
          {["/health","/cost","/eval"].includes(path) && <React.Suspense fallback={<Spin/>}><Insights live={data.live} key={base+path} base={base} auth={auth} path={path}/></React.Suspense>}
          {path === "/" && (
            <>
              <section className="stats">
                {[
                  ["累计请求", num(t.requests)],
                  [
                    "成功率",
                    t.requests
                      ? ((100 * t.success) / t.requests).toFixed(1) + "%"
                      : "—",
                  ],
                  ["已知 Token", num(t.tokens)],
                  ["平均首字耗时", t.ttft == null ? "—" : num(t.ttft) + " ms"],
                ].map(([k, v]) => (
                  <div key={k}>
                    <small>{k}</small>
                    <strong>{v}</strong>
                  </div>
                ))}
              </section>
              <section>
                <h2>
                  推理路径{" "}
                  <NavLink to="/models">
                    管理发布 <ArrowUpRight size={15} />
                  </NavLink>
                </h2>
                <div className="flow">
                  {[
                    ["请求入口", "nexus-chat", Terminal],
                    ["路由版本", "v" + active.revision + (active.baseline ? " · 灰度" : ""), Layers],
                    [active.provider, active.model, Boxes],
                  ].map(([name, val, Icon]: any, i) => (
                    <React.Fragment key={i}>
                      {i > 0 && <ArrowRight size={19} />}
                      <div>
                        <Icon size={21} />
                        <div>
                          <small>{name}</small>
                          <b>{val}</b>
                        </div>
                      </div>
                    </React.Fragment>
                  ))}
                </div>
                <footer>
                  策略版本 {policy.version}　·　已加载 {policy.ack}　·　
                  {t.unknown} 条用量待核对
                </footer>
              </section>
              <section>
                <h2>
                  最近请求{" "}
                  <NavLink to="/usage">
                    全部记录 <ArrowUpRight size={15} />
                  </NavLink>
                </h2>
                {table(usage.slice(0, 5))}
              </section>
            </>
          )}
          {path === "/models" && (
            <>
              <section>
                <h2>模型渠道
                  {canRelease && !active.baseline && <Button
                    disabled={busy || !synced || !rolloutEnabled || !candidates.length}
                    onClick={() => setRollout({project:p,revision:active.revision,target:candidates[0].id,percent:10})}
                  >灰度发布</Button>}
                </h2>
                {active.baseline && <Alert type="info" showIcon
                  message={active.model + " · 灰度 " + active.percent + "%"}
                  description={<>
                    <div>稳定版本 v{active.baseline} · {active.stable} 占 {100-active.percent}% 密钥桶。</div>
                    <p>候选样本 {active.window?.samples ?? 0} / {active.recovery?.required??5}，失败 {active.window?.failures ?? 0} 次。失败达到 {active.recovery?.threshold??3} 次时自动回退。</p>
                    <Popconfirm title="将候选模型全量发布？" onConfirm={() => change("/revisions", {deployment:active.id,expected:active.revision,idem:crypto.randomUUID()})}>
                      <Button disabled={busy || !rolloutEnabled || !synced} type="primary">全量发布</Button>
                    </Popconfirm>{" "}
                    <Popconfirm title="退出灰度并恢复稳定版本？" onConfirm={() => change("/revisions",{deployment:active.stable_id,expected:active.revision,idem:crypto.randomUUID()})}>
                      <Button disabled={busy || !rolloutEnabled}>回退到稳定版</Button>
                    </Popconfirm>
                  </>}
                />}
                {active.automatic && <Alert type="warning" message={"候选模型故障，已自动回退到 " + active.model} />}
                {!active.baseline && !candidates.length && <p>登记同渠道的第二个模型后可开始灰度。</p>}
                {rollout && rollout.project===p && <Modal open title="按项目密钥灰度发布"
                  onCancel={()=>setRollout(null)} okText="开始灰度" cancelText="取消"
                  confirmLoading={busy} okButtonProps={{disabled:active.revision!==rollout.revision || !synced || !rolloutEnabled}}
                  onOk={()=>change("/revisions",{deployment:rollout.target,expected:rollout.revision,percent:rollout.percent,idem:crypto.randomUUID()})}>
                  <p>当前模型 {active.model}。同一密钥固定使用一个模型，实际请求占比取决于各密钥流量。</p>
                  <Form layout="vertical" component={false}>
                    <Form.Item label="候选模型">
                      <Select value={rollout.target} onChange={(target)=>setRollout({...rollout,target})}
                        options={candidates.map(m=>({label:m.model,value:m.id}))} />
                    </Form.Item>
                    <Form.Item label="候选密钥桶比例">
                      <Select value={rollout.percent} onChange={(percent)=>setRollout({...rollout,percent})}
                        options={[5,10,25,50,75].map(value=>({value,label:value+"%"}))}/>
                    </Form.Item>
                  </Form>
                  <p>按项目已批准的恢复策略自动回退，不会自动扩量。</p>
                  {active.revision!==rollout.revision && <Alert type="warning" message="版本已变化，请重新选择。"/>}
                </Modal>}
                <p>
                  {data.live ? "当前仅允许 OpenAI 真实推理，按项目预算和供应商实际用量计费。" : data.enabled === "mock"
                    ? "本地模式仅开放模拟渠道发布。托管模型须显式开启。"
                    : ["ollama", "vllm", "sglang"].includes(data.enabled)
                      ? "已开启自托管渠道 " +
                        data.enabled +
                        "，请确认本地模型服务已就绪。"
                      : "已开启 " +
                        data.enabled +
                        "，发布后将消耗真实额度。每次网关启动最多两次。"}
                </p>
                <Table
                  rowKey="id"
                  scroll={{ x: 550 }}
                  dataSource={models}
                  columns={[
                    { title: "上游模型", dataIndex: "model" },
                    { title: "渠道", dataIndex: "provider" },
                    {
                      title: "登记时间 · 北京",
                      dataIndex: "created",
                      render: stamp,
                    },
                    { title: "操作", render: (_, r) => publish(r) },
                  ]}
                />
              </section>
              <section>
                <h2>发布历史 · 最近 50 版</h2>
                <Table
                  rowKey="revision"
                  scroll={{ x: 540 }}
                  dataSource={history}
                  columns={[
                    { title: "版本", dataIndex: "revision" },
                    { title: "模型", dataIndex: "model" },
                    {
                      title: "发布时间 · 北京",
                      dataIndex: "created",
                      render: stamp,
                    },
                    { title: "重新发布", render: (_, r) => publish(r) },
                  ]}
                />
              </section>
            </>
          )}
          {path === "/keys" && canIssue && (
            <section>
              <h2>项目密钥</h2>
              <p>平滑轮换时，先创建并分发新密钥，确认客户端已切换后再交接。仅本人签发且有效期超过 15 分钟的两把密钥可交接。按密钥绑定的灰度分桶与费用归属请单独核对。</p>
              <p>
                仅用于当前项目的推理接口。撤销后，离线网关最多可能继续接受请求
                15 秒。
              </p>
              <Table
                rowKey="id"
                scroll={{ x: 540 }}
                dataSource={keys}
                columns={[
                  { title: "名称", render:(_,k)=><>{k.label} · {k.id.slice(0,8)}{k.replaced_by&&<div>已交接至 {k.replaced_by.slice(0,8)}，原到期 {stamp(k.prior_expiry!)}</div>}</> },
                  {
                    title: "到期时间 · 北京",
                    dataIndex: "expires",
                    render: stamp,
                  },
                  {
                    title: "状态",
                    render: (_, k) =>
                      k.active ? "可用" : k.revoked ? "已撤销" : "已过期",
                  },
                  {
                    title: "操作",
                    render: (_, k) =>
                      k.active && ((!scope.role.startsWith("C_")&&scope.role!=="OPERATOR") || k.issued_by===login) ? (
                        <Space wrap>
                        {eligible.includes(k)&&eligible.length>1&&<Button disabled={busy} onClick={()=>chooseKey(k)}>交接</Button>}
                        <Popconfirm
                          title={"确认撤销 " + k.label + "？"}
                          onConfirm={() =>
                            change("/keys/" + k.id + "/revoke", {})
                          }
                        >
                          <Button danger disabled={busy}>
                            撤销
                          </Button>
                        </Popconfirm></Space>
                      ) : (
                        "—"
                      ),
                  },
                ]}
              />
            </section>
          )}
          {["/fleet", "/lab", "/cluster"].includes(path) && (
            <React.Suspense fallback={<Spin/>}><Fleet live={data.live} key={path} path={path} base={base} auth={auth} /></React.Suspense>
          )}
          {path === "/usage" && (
            <>
            <section className="cost">
              <h2>OpenAI 用量与费用</h2>
              <div className="stats">
                <div>预估费用 · USD<strong>{usd(t.estimated_usd)}</strong></div>
                <div>缓存输入 Token<strong>{num(t.cached_tokens)}</strong></div>
                <div>缓存占输入比例<strong>{t.priced_input && t.cached_tokens != null
                  ? (100 * t.cached_tokens / t.priced_input).toFixed(1) + "%" : "—"}</strong></div>
                <div>已估算 / 总请求<strong>{num(t.priced_requests)} / {num(t.openai_requests)}</strong></div>
              </div>
              <footer>本项目累计 · 按 GPT-4.1 mini / GPT-4.1 标准文本价估算，仅统计明细完整的请求。
                {t.openai_requests - t.priced_requests} 条未估算。实际费用以 OpenAI 账单为准。</footer>
            </section>
            <section>
              <h2>请求明细</h2>
              <p>
                项目共 {t.requests} 条，未知用量 {t.unknown} 条。展开查看路由和分段耗时。
              </p>
              <Input.Search
                key={filter}
                defaultValue={filter}
                placeholder="请求编号或链路编号"
                allowClear enterButton="查询"
                style={{maxWidth:480,marginBottom:16}}
                onSearch={(raw) => {
                  const value=raw.trim().toLowerCase();
                  if (value && !/^(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/.test(value)) {
                    message.warning("请输入完整的请求编号或链路编号");
                    return;
                  }
                  setPage(1);
                  setFilter(value);
                }}
              />
              {trace && <Tag closable onClose={() => { setFilter(""); setPage(1); }}>匹配 {usage[0]?.matches ?? 0} 条</Tag>}
              {table(usage)}
              <Pagination
                style={{ marginTop: 18 }}
                current={page}
                pageSize={20}
                total={trace ? usage[0]?.matches ?? 0 : t.requests}
                showSizeChanger={false}
                onChange={setPage}
              />
            </section>
            </>
          )}
          {path === "/chat" && data.live && active.provider!=="openai" && <Alert type="warning" message="当前项目未授权外部推理，请切换至研发项目。"/>}
          {path === "/chat" && (!data.live || active.provider==="openai") && (
            <Chat live={data.live}
              key={p+"-"+active.revision}
              p={p}
              route={active}
              ready={
                synced &&
                ((!data.live && active.provider === "mock") || active.provider === data.enabled)
              }
              refresh={() => q.refetch()}
            />
          )}
        </article>
      </main>
      <Modal open={!!handoff} title="确认密钥交接" footer={null} destroyOnHidden onCancel={()=>chooseKey(undefined)}>
        {handoff&&<Form layout="vertical" onFinish={({next})=>change("/keys/"+handoff.id+"/transition/"+next,{})}>
          <p>{handoff.label} · {handoff.id.slice(0,8)} 将在确认后 15 分钟自动到期，无法撤销此交接。</p>
          <Form.Item name="next" label="已分发的新密钥" rules={[{required:true}]}>
            <Select options={eligible.filter(k=>k.id!==handoff.id).map(k=>({value:k.id,label:k.label+" · "+k.id.slice(0,8)+" · "+stamp(k.expires)}))}/>
          </Form.Item>
          <Button type="primary" loading={busy} htmlType="submit" disabled={!eligible.some(k=>k.id===handoff.id)}>客户端已切换，开始交接</Button>
        </Form>}
      </Modal>
      <Modal
        open={!!dialog}
        destroyOnHidden
        title={dialog === "key" ? "创建密钥" : "登记模型"}
        footer={null}
        onCancel={() => open("")}
      >
        <Form
          layout="vertical"
          onFinish={(v) => change(dialog === "key" ? "/keys" : "/models", v)}
          initialValues={{ hours: Math.min(24,scope.hours||720), provider: data.live ? "openai" : "mock" }}
        >
          {dialog === "key" ? (
            <>
              <Form.Item
                label="名称"
                name="label"
                rules={[{ required: true, whitespace: true }]}
              >
                <Input maxLength={48} />
              </Form.Item>
              <Form.Item label="有效期" name="hours">
                <Select
                  options={Array.from(new Set([1,24,168,720,scope.hours||720])).filter(x=>x<=(scope.hours||720)).sort((a,b)=>a-b).map((value) => ({
                    value,
                    label: value + " 小时",
                  }))}
                />
              </Form.Item>
            </>
          ) : (
            <>
              <Form.Item label="渠道" name="provider">
                <Select
                  onChange={setProvider}
                  options={(p !== 2
                    ? (data.live ? ["openai"] : ["mock", "openai", "bailian", "deepseek", "gemini", "anthropic", "ollama", "vllm", "sglang"])
                    : ["mock"]
                  ).map((value) => ({ value }))}
                />
              </Form.Item>
              <Form.Item
                key={provider}
                preserve={false}
                label="模型 ID"
                name="model"
                rules={[
                  {
                    required: true,
                    pattern:
                      provider === "mock"
                        ? /^mock-[a-z0-9-]{1,40}$/
                        : provider === "openai"
                          ? /^gpt-4\.1(-mini)?$/
                          : ["deepseek","gemini","anthropic"].includes(provider)
                            ? /^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$/
                          : provider === "ollama"
                            ? /^qwen3:8b$/
                            : provider === "bailian"
                              ? /^qwen-plus$/
                              : /^nexus-chat$/,
                    message: "请使用提示格式",
                  },
                ]}
              >
                <Input
                  placeholder={
                    provider === "mock"
                      ? "mock-demo"
                      : provider === "openai"
                        ? "gpt-4.1-mini 或 gpt-4.1"
                        : ["deepseek","gemini","anthropic"].includes(provider)
                            ? "与渠道环境配置一致的模型 ID"
                          : provider === "ollama"
                          ? "qwen3:8b"
                          : provider === "bailian"
                            ? "qwen-plus"
                            : "nexus-chat"
                  }
                />
              </Form.Item>
            </>
          )}
          <Button loading={busy} htmlType="submit" type="primary">
            保存
          </Button>
        </Form>
      </Modal>
      <Modal
        title="密钥仅显示一次"
        open={!!secret}
        onCancel={() => show("")}
        footer={<Button onClick={() => show("")}>已保存</Button>}
      >
        <Typography.Paragraph copyable>{secret}</Typography.Paragraph>
      </Modal>
    </div>
  );
}

function Chat({
  live,
  p,
  route,
  ready,
  refresh,
}: {
  p: number;
  route: Route;
  live: boolean;
  ready: boolean;
  refresh: () => void;
}) {
  const singleOnly=["deepseek","gemini","anthropic"].includes(route.provider)
  const [mode, setMode] = useState(singleOnly?"单次":"流式");
  const [auto, setAuto] = useState(false);
  const [scalar,setScalar]=useState(false);
  const [multi,setMulti]=useState(false);
  const [turns,setTurns]=useState<{role:string;content:string}[]>([]);
  const [template,setTemplate]=useState(false);
  const [vector,setVector]=useState(false);
  const [cache, setCache] = useState(false);
  const [text, input] = useState("你好"),
    [key, setKey] = useState(""),
    [out, output] = useState(""),
    [info, setInfo] = useState(""),
    [busy, setBusy] = useState(false);
  const [pin,setPin]=useState("")
  const [session,reset]=useState(0)
  const [sessionName,nameSession]=useState<string>(()=>crypto.randomUUID())
  const [recall,enableRecall]=useState(false)
  const [compress,enableCompress]=useState(false)
  const [budget,setBudget]=useState(2048)
  const [compression,showCompression]=useState("")
  const [endUser,setEndUser]=useState("")
  const adaptive=live&&p===1&&multi&&compress&&!scalar&&!template
  let messages=scalar?[{role:"system",content:sqlProfile.system},{role:"user",content:sqlProfile.prefix+text}]:[...(multi?turns:[]),{role:"user",content:pin?"以下为用户审核的背景资料，仅供参考："+JSON.stringify(pin)+"\n当前问题："+text:text}];
  let retained=!adaptive&&messages.length>9?[...messages.slice(0,2),...messages.slice(-7)]:messages;
  const tooLong=!adaptive&&live&&retained.reduce((n,m)=>n+new TextEncoder().encode(m.content).length,0)>16384;
  function remember(answer:string){
    if(multi&&answer)setTurns([...retained,{role:"assistant",content:answer}]);
  }
  const ref = useRef<AbortController | null>(null);
  useEffect(() => () => ref.current?.abort(), []);
  async function run() {
    const a = new AbortController();
    ref.current = a;
    setBusy(true);
    output("");
    setInfo("正在连接…");
    try {
      const resp = await fetch("/v1/chat/completions", {
        method: "POST",
        signal: a.signal,
        headers: {
          "X-Expected-Project": String(p),
          Authorization: "Bearer " + key,
          ...(endUser.trim()?{"X-Nexus-User":endUser.trim()}:{}),
          "X-Nexus-Context": adaptive?"auto":multi?"window":"off",
          ...(adaptive?{"X-Nexus-Budget":String(budget),"X-Nexus-Session":sessionName,"X-Nexus-Recall":recall?"on":"off"}:{}),
          "X-Nexus-Prompt": template?"active":"off",
          "X-Nexus-Route": auto ? "auto" : "default",
          "X-Nexus-Cache": cache && !pin && mode === "单次" ? (vector?"vector":"semantic") : "off",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          model: "nexus-chat",
          stream: mode === "流式",
          max_tokens: scalar?384:live ? 1024 : ["openai", "bailian","deepseek","gemini","anthropic"].includes(route.provider) ? 32 : 128,
          messages,
        }),
      });
      if(adaptive&&resp.ok)showCompression(" 输入 "+resp.headers.get("X-Context-Before")+" → "+resp.headers.get("X-Context-After")+" Token · 已覆盖 "+resp.headers.get("X-Context-Covered")+" 轮 · "+(resp.headers.get("X-Summary-Id")?"新增付费摘要":resp.headers.get("X-Context-Covered")==="0"?"无需摘要":"复用摘要"))
      if (!resp.ok || !resp.body)
        throw Error(
          resp.status === 401
            ? "密钥无效或尚未同步"
            : "请求失败 · " + resp.status,
        );
      const routeInfo =
        "v" +
        resp.headers.get("X-Route-Revision") +
        " · " +
        reason(resp.headers.get("X-Route-Reason"))+(multi?" · 裁剪 "+resp.headers.get("X-Context-Dropped-Bytes")+" 字节":"")+(template?" · 提示词 v"+resp.headers.get("X-Prompt-Version"):"");
      if (mode === "单次") {
        const data = await resp.json();
        output(data.choices[0].message.content);
        if(scalar){
          const valid=data.choices[0].finish_reason==="stop"&&/^-?(0|[1-9][0-9]*)$/.test(data.choices[0].message.content.trim());
          setInfo(routeInfo+(valid?" · 整数格式通过，数值未经数据库验证":" · 格式不符或回答截断，未自动重试"));
          return;
        }
        if(data.choices[0].finish_reason==="stop")remember(data.choices[0].message.content);
        const sim=resp.headers.get("X-Vector-Similarity");
        const tokens=resp.headers.get("X-Embedding-Tokens");
        const saved = resp.headers.get("X-Saved-Nanousd");
        setInfo(
          routeInfo + (sim?" · 向量相似度 "+sim:"")+(tokens?" · 嵌入 "+tokens+" Token":"")+(resp.headers.get("X-Cache-Source")==="fallback"?" · 向量未启用或不匹配":"") +
            (resp.headers.get("X-Nexus-Cache") === "hit"
              ? " · 缓存命中 · 节省 " +
                resp.headers.get("X-Saved-Tokens") +
                " Token" +
                (saved ? " · 约 $" + (Number(saved) / 1e9).toFixed(9) : "")
              : cache
                ? " · 缓存未命中"
                : " · 已完成"),
        );
        return;
      }
      const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
      let answer="",complete=false;
      let pending = "",
        done = false;
      setInfo("生成中");
      for (;;) {
        const chunk = await reader.read();
        if (chunk.done) break;
        const blocks = (pending + chunk.value).split("\n\n");
        pending = blocks.pop()!;
        for (const block of blocks) {
          const data = block.slice(6);
          if (data === "[DONE]") done = true;
          else {
            const choice=JSON.parse(data).choices[0];
            const value = choice?.delta.content || "";
            answer+=value;
            if(choice?.finish_reason==="stop")complete=true;
            output((old) => old + value);
          }
        }
      }
      if(done&&complete)remember(answer);
      setInfo(done ? "已完成 · " + routeInfo : "上游中断");
    } catch (e) {
      setInfo(a.signal.aborted ? "已取消" : (e as Error).message);
    } finally {
      setBusy(false);
      refresh();
    }
  }
  return (
    <section>
      <h2>nexus-chat　/　{route.model}</h2>
      <p>
        输入当前项目的推理密钥。
        {live ? "消息将发送至 OpenAI 并计费。输入最多 16 KiB，本页最多输出 1024 Token。" : route.provider === "mock"
          ? "模拟渠道将返回固定文本，输入 !slow 可测试取消。"
          : ["ollama", "vllm", "sglang"].includes(route.provider)
            ? "自托管渠道 " + route.provider + "，消息发送至本机模型服务。"
            : "当前渠道为 " +
              route.provider +
              "，提交将外发并可能计费。限单条消息 512 字节，最多输出 32 Token。"}
      </p>
      <Input.Password
        placeholder="项目密钥 nx_…"
        value={key}
        disabled={busy}
        onChange={(e) => {reset(n=>n+1);nameSession(crypto.randomUUID());enableRecall(false);setPin("");setTurns([]);showCompression("");output("");setInfo("");setEndUser("");setKey(e.target.value)}}
        autoComplete="off"
      />
      <Space wrap style={{ marginTop: 16 }}>
        <Segmented
          disabled={busy}
          options={[
            ...(singleOnly?[]:["流式"]),
            "单次",
            ...(route.provider === "mock" || route.provider === "openai"
              ? ["批量"]
              : []),
          ]}
          value={mode}
          onChange={(v) => {
            setTurns([]);showCompression("");setMulti(false);setScalar(false);setPin("");setMode(String(v));
            output("");
            setInfo("");
          }}
        />
        <Checkbox
          disabled={busy||scalar}
          checked={auto}
          onChange={(e) => setAuto(e.target.checked)}
        >
          智能路由
        </Checkbox>
        {live&&mode==="单次"&&<Checkbox checked={scalar} disabled={busy} onChange={e=>{
          setPin("");setScalar(e.target.checked);setTurns([]);showCompression("");setMulti(false);setAuto(false);setCache(false);setTemplate(false);setInfo("");output("");
        }}>SQL 整数结果</Checkbox>}
        {live&&mode!=="批量"&&!scalar&&<Checkbox disabled={busy} checked={multi} onChange={e=>{setTurns([]);showCompression("");setCache(false);setMulti(e.target.checked)}}>多轮窗口</Checkbox>}
        {live && mode!=="批量" && !scalar && <Checkbox disabled={busy} checked={template} onChange={e=>{setTurns([]);showCompression("");setTemplate(e.target.checked);setCache(false)}}>使用已发布提示词（关闭缓存）</Checkbox>}
        {mode !== "流式" && !template && !multi && !scalar && (
          <Checkbox
            disabled={busy}
            checked={cache}
            onChange={(e) => setCache(e.target.checked)}
          >
            语义缓存
          </Checkbox>
        )}
        {mode==="单次"&&cache&&<Checkbox checked={vector} disabled={busy} onChange={e=>setVector(e.target.checked)}>向量匹配</Checkbox>}
      </Space>
      {mode==="单次"&&cache&&vector&&<p>试发“什么是连续批处理？”和“连续批处理是什么？”。启用在线嵌入时，符合条件的定义问句会发往 OpenAI 并单独计费。</p>}
      {scalar&&<p>只输入预期返回一个整数的公开 PostgreSQL 查询。文本会发往 OpenAI，最多输出 384 Token。此模式不执行 SQL，只检查整数格式。请用数据库核对数值。</p>}
      {live&&mode!=="批量"&&<div><Input style={{maxWidth:280,marginTop:12}} placeholder="终端用户代号（可选，仅用于成本归属）" maxLength={64} value={endUser} disabled={busy} onChange={e=>setEndUser(e.target.value.replace(/[^a-zA-Z0-9_.-]/g,""))}/></div>}
      {live&&p===1&&multi&&!template&&<p><Checkbox checked={compress} disabled={busy} onChange={e=>enableCompress(e.target.checked)}>超限自动摘要</Checkbox>输入预算 <Select disabled={busy} value={budget} options={[512,1024,2048,4096,8192].map(value=>({value,label:value+" Token"}))} onChange={setBudget}/> 启用后按密钥和会话保存明确声明的偏好。超出预算或 32 条消息时调用 OpenAI 摘要，单独计费。{adaptive&&compression}</p>}
      {adaptive&&<><Checkbox disabled={busy} checked={recall} onChange={e=>enableRecall(e.target.checked)}>自动关联同密钥已保存的向量记忆（另计嵌入费用）</Checkbox>
      {!busy&&<SessionPanel key={session} token={key} name={sessionName} setName={x=>{nameSession(x);setTurns([]);showCompression("");setPin("")}}/>}</>}
      {multi&&<p>已保留 {turns.length/2} 轮。{adaptive?"服务端保留最近完整轮次、摘要与明确偏好。":"发送时保留首轮和最近三轮，较早的中间信息会丢失。"}更换密钥、模式或提示词会清空历史。<Button disabled={busy} size="small" onClick={()=>{setTurns([]);showCompression("")}}>清空历史</Button></p>}
      {auto && (
        <p>
          仅灰度候选组可按复杂度、成本与近期延迟选模。其他请求沿用固定版本。
        </p>
      )}
      {cache && mode !== "流式" && (
        <p>
          同密钥、同版本下复用 5
          分钟内的常见定义问答或相同输入。请勿用于实时数据。
        </p>
      )}
      {mode === "批量" ? (
        <Batch
          token={key}
          p={p}
          ready={ready}
          live={live}
          paid={route.provider === "openai"}
          auto={auto}
          cache={cache}
        />
      ) : (
        <>
          {tooLong && <p role="alert">消息超过 16 KiB，请缩短后发送。</p>}
          <Input.TextArea
            style={{ margin: "16px 0" }}
            rows={4}
            value={text}
            onChange={(e) => input(e.target.value)}
          />
          {live&&p===1&&!scalar&&<React.Suspense fallback={<Spin/>}><AssistantTools key={session} pin={pin} setPin={setPin} token={key} turns={turns} text={text} disabled={busy||!ready}/></React.Suspense>}
          {busy ? (
            <Button onClick={() => ref.current?.abort()}>停止生成</Button>
          ) : (
            <Button
              type="primary"
              icon={<Send size={15} />}
              disabled={!ready || !key || !text.trim() || (tooLong)}
              onClick={run}
            >
              发送请求
            </Button>
          )}
          <div className="result" aria-live="polite">
            <small>{info || "等待请求"}</small>
            <p>{out}</p>
          </div>
        </>
      )}
    </section>
  );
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
