import {useEffect,useRef,useState} from "react"
import {Button} from "antd"
import {NavLink} from "react-router-dom"
import {Activity,Boxes,KeyRound,Terminal,Layers,LogOut,Search,ChartNoAxesCombined,Wallet,ListChecks,LayoutDashboard,Server,FlaskConical,ReceiptText,ShieldCheck,BellRing} from "lucide-react"
import {brand} from "./Shell"
import {centers,studioTabs,evolutionTabs,visible} from "./Catalog"
import {platformTabs} from "./PlatformTabs"

const tabs = [
  ["/", "运行概览", LayoutDashboard],
  ["/models", "模型发布", Boxes],
  ["/keys", "访问密钥", KeyRound],
  ["/chat", "在线调试", Terminal],
  ["/usage", "请求记录", Layers],
  ["/fleet", "流量管理", Activity],
  ["/lab", "性能实验", FlaskConical],
  ["/cluster", "算力中心", Server],
  ["/health", "服务目标", ChartNoAxesCombined],
  ["/cost", "成本分析", Wallet],
  ["/eval", "模型评测", ListChecks],
  ...platformTabs,
  ...studioTabs,
  ...evolutionTabs,
  ["/billing","费用对账",ReceiptText],
  ["/incidents","告警处置",BellRing],
  ["/access","组织与审计",ShieldCheck],
] as const;

const groups=centers.map(([group,paths])=>({
  group, entries:paths.flatMap(path=>tabs.filter(([to])=>to===path))
}))

export function pageContext(path:string){
  return {
    group:groups.find(g=>g.entries.some(([to])=>to===path))?.group,
    title:tabs.find(([to])=>to===path)?.[1]??"运行概览"
  }
}

export function Navigation({path,platform,live,issue,billing,release,logout}:{
  path:string;platform:boolean;live:boolean;issue:boolean;billing:boolean;release:boolean;logout:()=>void
}){
  const [expanded,expand]=useState(false)
  const [query,search]=useState("")
  const input=useRef<HTMLInputElement>(null)
  const menu=useRef<HTMLElement>(null)
  const term=query.trim().toLowerCase()
  const results=groups.map(({group,entries})=>({
    group,entries:entries.filter(([to,label])=>visible(to,platform,live,issue,billing,release)
      && (group+" "+label).toLowerCase().includes(term))
  })).filter(g=>g.entries.length)
  function reset(){
    search("")
    expand(false)
  }
  useEffect(reset,[path])
  useEffect(()=>{
    function shortcut(event:KeyboardEvent){
      if(!(event.ctrlKey||event.metaKey)||event.key.toLowerCase()!=="k"||document.querySelector('[role="dialog"]'))return
      event.preventDefault()
      if(window.innerWidth<=900)expand(true)
      requestAnimationFrame(()=>{
        input.current?.focus()
        input.current?.select()
      })
    }
    const mobile=window.matchMedia("(max-width:900px)")
    mobile.addEventListener("change",reset)
    window.addEventListener("keydown",shortcut)
    return ()=>{
      mobile.removeEventListener("change",reset)
      window.removeEventListener("keydown",shortcut)
    }
  },[])
  useEffect(()=>{
    const nav=menu.current
    if(!nav)return
    if(term||expanded){nav.scrollTo(0,0);return}
    const current=nav.querySelector<HTMLElement>("a.active")
    if(!current)return
    const rect=current.getBoundingClientRect(),box=nav.getBoundingClientRect()
    if(rect.top<box.top||rect.bottom>box.bottom)nav.scrollTop+=rect.top-box.top-44
    nav.scrollLeft+=rect.left-box.left-box.width/3
  },[path,term,expanded])
  return <aside>
    {brand}
    <button className="expandNav" aria-controls="workspace-menu" aria-expanded={expanded}
      onClick={()=>expanded?reset():expand(true)}>{expanded?"收起":"全部功能"}</button>
    <div className={"menuSearch"+(expanded?" expanded":"")}>
      <label>
        <Search size={16}/>
        <input ref={input} type="search" placeholder="搜索功能或分组" aria-label="搜索功能或分组"
          value={query} onChange={e=>search(e.target.value)}
          onKeyDown={e=>{
            if(e.nativeEvent.isComposing)return
            if(e.key==="Escape")search("")
            if(e.key==="Enter"&&term)menu.current?.querySelector("a")?.click()
          }}/>
        {!query&&<kbd>⌘ K</kbd>}
      </label>
    </div>
    <nav ref={menu} aria-label="工作区功能" id="workspace-menu" className={expanded?"expanded":""}>
      {results.map(({group,entries})=><div className="menuGroup" key={group}>
        <span className="navGroup">{group}</span>
        {entries.map(([to,label,Icon])=><NavLink key={to} to={to} onClick={()=>{reset();window.scrollTo(0,0)}}><Icon size={17}/>{label}</NavLink>)}
      </div>)}
      {!results.length&&<p role="status">没有匹配的功能</p>}
    </nav>
    <div className="bottom">
      <span>推理平台</span>
      <Button type="text" onClick={logout} icon={<LogOut size={16}/>}>退出登录</Button>
    </div>
  </aside>
}
