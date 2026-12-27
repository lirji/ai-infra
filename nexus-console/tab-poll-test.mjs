// 仅访问随机端口的真实构建产物，身份与权限均来自本测试的模拟接口。
import {preview} from "vite"
import {pendingIdentity} from "./pending-identity.mjs"
import {chromium} from "playwright"
import assert from "node:assert/strict"
import {setTimeout as delay} from "node:timers/promises"

const server=await preview({configFile:false,build:{outDir:process.env.NEXUS_TEST_SITE??"dist"},preview:{host:"127.0.0.1",port:0}})
const root="http://127.0.0.1:"+server.httpServer.address().port+"/"
const browser=await chromium.launch({channel:process.env.NEXUS_TEST_BROWSER==="bundled"?undefined:"chrome",headless:true})
const context=await browser.newContext()
try{
  const tokens=["a","b","c"].map(ch=>"Nexus "+ch.repeat(48))
  const errors=[],seen=[],messages=[]
  let logins=0,onlySecond=false,revoked=false
  context.on("weberror",error=>errors.push(error.error().message))
  await context.exposeFunction("watchSignal",(name,value)=>messages.push([name,value]))
  await context.addInitScript(()=>{
    if(location.search.includes("fallback=1")){
      Object.defineProperty(window,"BroadcastChannel",{value:undefined})
      Object.defineProperty(navigator,"locks",{value:undefined})
      return
    }
    const send=BroadcastChannel.prototype.postMessage
    BroadcastChannel.prototype.postMessage=function(message){
      window.watchSignal(this.name,message)
      return send.call(this,message)
    }
  })
  function identity(token){
    const projects=token===tokens[0]?(onlySecond?[2]:[1,2]):[3]
    return {login:token===tokens[0]?"alpha":"beta",platform:false,projects:projects.map(id=>({
      id,enabled:true,name:"项目"+id,title:"验证组",role:"VIEWER",tenant:"demo",permissions:["MONITOR"]}))}
  }
  await context.route("**/*",async route=>{
    const req=route.request(),url=req.url(),auth=req.headers().authorization
    if(!url.startsWith(root))return route.abort()
    if(!url.startsWith(root+"admin/v1/"))return route.continue()
    if(url.endsWith("/sso"))return route.fulfill({json:{enabled:false}})
    if(new URL(url).pathname.endsWith("/session")&&req.method()==="POST"){
      const token=tokens[logins++]
      return route.fulfill({json:{id:token.slice(6),identity:identity(token)}})
    }
    if(new URL(url).pathname.endsWith("/session")&&req.method()==="DELETE"){
      if(auth===tokens[0])revoked=true
      return route.fulfill({status:204})
    }
    if(url.endsWith("/tenancy")){
      assert(tokens.includes(auth))
      seen.push({tab:req.frame().page(),auth})
      return route.fulfill(auth===tokens[0]&&revoked?{status:401}:{json:identity(auth)})
    }
    return route.fulfill({status:503})
  })
  const shown=async(tab,id)=>tab.getByText(new RegExp("验证组 .*项目"+id)).first().waitFor({timeout:5000})
  async function login(fallback=false){
    const id=logins===0?1:3
    const tab=await context.newPage()
    await tab.goto(root+(fallback?"?fallback=1":""))
    await tab.locator("#user").fill("tester")
    await tab.locator("#password").fill("fixture")
    await tab.locator("button[type=submit]").click()
    await shown(tab,id)
    return tab
  }
  async function duplicate(tab,id){
    const created=context.waitForEvent("page")
    await tab.evaluate(()=>{window.open("/","_blank")})
    const copy=await created
    await shown(copy,id)
    return copy
  }
  async function until(condition,ms=11500){
    const deadline=Date.now()+ms
    while(!condition()){
      assert(Date.now()<deadline,"未观察到预期的复核或联动")
      await delay(50)
    }
  }
  const first=await login()
  const copy=await duplicate(first,1)
  const other=await login()
  const fallback=await login(true)
  // 独立会话的定时复核失败时，既不能宣布验证通过，也不能让复制页立即集中请求。
  const otherName=await other.evaluate(()=>"nexus.poll."+sessionStorage.getItem("nexus.poll"))
  await other.route(root+"admin/v1/tenancy",route=>{
    seen.push({tab:other,auth:tokens[1]})
    return route.fulfill({status:503,headers:{"Retry-After":"2"}})
  },{times:1})
  const count=auth=>seen.filter(s=>s.auth===auth).length
  seen.length=0
  await until(()=>tokens.every(t=>count(t)>0))
  // 时间窗大于定时器抖动。两个复制页总共一次，独立会话和降级浏览器各自复核。
  await delay(1400)
  assert.deepEqual(tokens.map(count),[1,1,1])
  await other.getByText(/暂时无法验证登录状态/).waitFor({timeout:3000})
  assert(!messages.some(([name])=>name===otherName))
  const active=seen.find(s=>s.auth===tokens[0]).tab
  const remaining=active===first?copy:first
  await active.close()
  seen.length=0
  await until(()=>count(tokens[0])>0)
  assert.equal(seen.find(s=>s.auth===tokens[0]).tab,remaining)
  await remaining.waitForLoadState("networkidle")
  await shown(other,3)
  console.log("PASS failed poll does not broadcast, independent session recovers")
  // 持锁页长时间不回信时，另一页在一个轮询周期后独立核验。测试前先模拟后台唤醒。
  await remaining.evaluate(()=>{
    Object.defineProperty(document,"visibilityState",{configurable:true,value:"hidden"})
    Object.defineProperty(document,"hidden",{configurable:true,value:true})
    document.dispatchEvent(new Event("visibilitychange",{bubbles:true}))
  })
  seen.length=0
  await remaining.evaluate(()=>{
    delete document.visibilityState
    delete document.hidden
    document.dispatchEvent(new Event("visibilitychange",{bubbles:true}))
    for(let i=0;i<5;i++)window.dispatchEvent(new Event("focus"))
  })
  await until(()=>count(tokens[0])>0,3000)
  await delay(180)
  assert.equal(count(tokens[0]),1)
  const stalled=await remaining.evaluate(()=>new Promise(resolve=>{
    navigator.locks.request("nexus.poll."+sessionStorage.getItem("nexus.poll"),()=>new Promise(release=>{
      window.releaseCheck=release
      resolve(true)
    }))
  }))
  assert(stalled)
  seen.length=0
  await until(()=>count(tokens[0])>0)
  await remaining.evaluate(()=>window.releaseCheck())
  const sibling=await duplicate(remaining,1)
  const outdated=await pendingIdentity(sibling,root,identity(tokens[0]))
  onlySecond=true
  try{
    await remaining.evaluate(()=>window.dispatchEvent(new Event("focus")))
    await Promise.all([shown(remaining,2),shown(sibling,2),shown(other,3)])
  }finally{await outdated()}
  const late=await pendingIdentity(sibling,root,identity(tokens[0]))
  try{
    await remaining.getByText("退出登录",{exact:true}).first().click()
    await Promise.all([remaining,sibling].map(tab=>tab.locator("#password").waitFor({timeout:4000})))
  }finally{await late()}
  await Promise.all([remaining,sibling].map(async tab=>{
    assert(await tab.evaluate(()=>!Object.keys(sessionStorage).some(k=>k.startsWith("nexus."))))
  }))
  assert(revoked)
  await Promise.all([shown(other,3),shown(fallback,3)])
  assert(messages.some(([,value])=>value==="checked"))
  assert(messages.every(([name,value])=>/^nexus[.]poll[.][a-f0-9-]{36}$/.test(name)
    &&["checked","refresh","exit"].includes(value)))
  assert.deepEqual(errors,[])
  console.log("PASS duplicate tabs poll once, leader close, stalled lock, wake, focus and downgrade, logout, unrelated sessions, disabled browser APIs")
}finally{
  await context.close()
  await browser.close()
  await server.close()
}
