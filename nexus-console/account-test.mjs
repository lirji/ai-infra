// 在随机回环端口使用构建产物，只模拟后端响应，禁止连接真实身份服务。
import {preview} from "vite"
import {pendingIdentity} from "./pending-identity.mjs"
import {chromium} from "playwright"
import assert from "node:assert/strict"

const server=await preview({configFile:false,build:{outDir:process.env.NEXUS_TEST_SITE??"dist"},preview:{host:"127.0.0.1",port:0}})
const root="http://127.0.0.1:"+server.httpServer.address().port+"/"
const browser=await chromium.launch({channel:process.env.NEXUS_TEST_BROWSER==="bundled"?undefined:"chrome",headless:true})
try{
  const page=await browser.newPage({viewport:{width:390,height:844}})
  // 随机端口提供构建产物，两个固定域名均被截获，不能连到本机真实服务。
  const entry=await browser.newPage()
  const primary="http://127.0.0.1:19104/",standby="http://127.0.0.1:19204/"
  const requests=[]
  await entry.route("**/*",async route=>{
    const url=new URL(route.request().url())
    if(url.origin+"/"===primary)return route.fulfill({body:"primary",contentType:"text/html"})
    if(url.origin+"/"!==standby)return route.abort()
    if(url.pathname.startsWith("/admin/")){
      requests.push(url.pathname)
      return route.fulfill({json:{enabled:false}})
    }
    const asset=await fetch(root+url.pathname.slice(1))
    return route.fulfill({body:Buffer.from(await asset.arrayBuffer()),contentType:asset.headers.get("content-type")})
  })
  await entry.goto(standby+"?unused=private#/usage")
  await entry.waitForURL(primary+"#/usage")
  await entry.goto(standby+"#/usage?trace=private")
  await entry.waitForURL(primary+"#/")
  assert.deepEqual(requests,[])
  await entry.goto(standby+"?standby=1")
  await entry.locator("#password").waitFor()
  await entry.goto(standby+"?code=fake&state=fake")
  await entry.locator("#password").waitFor()
  assert.equal(entry.url(),standby+"?standby=1")
  await entry.reload()
  await entry.locator("#password").waitFor()
  await entry.goto(standby+"?emergency=1")
  await entry.getByText("返回统一登录").click()
  await entry.locator("#password").waitFor()
  assert.equal(entry.url(),standby+"?standby=1")
  assert.equal(requests.length,4)
  console.log("PASS primary redirect, explicit maintenance, callback isolation")
  // 浏览器崩溃后还原了中间状态。即使旧登录标识仍在，也只能恢复待撤销任务。
  const restored=await browser.newPage()
  const calls=[]
  await restored.addInitScript(()=>{
    sessionStorage.setItem("nexus.session","f".repeat(48))
    sessionStorage.setItem("nexus.revoking","e".repeat(48))
    sessionStorage.setItem("nexus.project","9")
    localStorage.setItem("ops.dark","1")
  })
  await restored.route("**/admin/**",route=>{
    const req=route.request()
    calls.push([req.method(),new URL(req.url()).pathname,req.headers().authorization])
    return route.fulfill(req.method()==="DELETE"?{status:401}:{json:{enabled:false}})
  })
  await restored.goto(root+"#/usage")
  await restored.getByText("退出尚未完成").waitFor()
  assert.deepEqual(calls,[])
  assert(await restored.evaluate(()=>!sessionStorage.getItem("nexus.session")&&!sessionStorage.getItem("nexus.project")&&!localStorage.getItem("ops.dark")))
  await restored.evaluate(()=>window.dispatchEvent(new Event("online")))
  await restored.locator("#password").waitFor()
  assert.deepEqual(calls,[["DELETE","/admin/v1/session","Nexus "+"e".repeat(48)],["GET","/admin/v1/sso",undefined]])
  assert(await restored.evaluate(()=>!sessionStorage.getItem("nexus.revoking")))
  await restored.close()
  console.log("PASS crash-state recovery, no stale authorization and terminal 401 cleanup")
  await entry.close()
  // 恢复标签页时，聚焦、主动复核及定时轮询都不能绕过服务端退避。
  await Promise.all([429,503].map(async status=>{
    const tab=await browser.newPage()
    const url=root+"admin/v1/tenancy"
    await tab.addInitScript(()=>sessionStorage.setItem("nexus.session","a".repeat(48)))
    const times=[]
    await tab.route(root+"admin/v1/**",route=>{
      if(route.request().url()!==url)return route.abort()
      times.push(Date.now())
      return route.fulfill({status,headers:{"Retry-After":"3"}})
    })
    await tab.goto(root)
    await tab.getByText(/暂时无法验证登录状态/).waitFor()
    const button=tab.getByRole("button",{name:/^重\s*试$/})
    assert(await button.isDisabled())
    assert(await tab.getByRole("button",{name:"退出登录"}).isEnabled())
    await tab.evaluate(()=>{
      window.dispatchEvent(new Event("focus"))
      const channel=new BroadcastChannel("nexus.permissions")
      channel.postMessage("refresh")
      channel.close()
    })
    await Promise.all([tab.waitForResponse(url,{timeout:7000}),button.click({timeout:6500})])
    assert.equal(times.length,2)
    assert(times[1]-times[0]>=3000)
    await tab.close()
  }))
  console.log("PASS identity 429 and 503 respect Retry-After across focus, permission hints and manual retry")
  const errors=[],views=[],sampleReads=[],lineReads=[]
  let legacyLogin=false,workspace=false,platform=false,platformReads=0,heartbeats=0,legacy=false
  page.on("pageerror",e=>errors.push(e.message))
  page.setDefaultTimeout(17000)
  const project=id=>({id,enabled:true,name:"项目"+id,title:"测试",role:"VIEWER",tenant:"lab",permissions:workspace?["MONITOR","WORKSPACE"]:["MONITOR"]})
  let projects=[project(1),project(2)],failure=false,revocations=0,bootstraps=0,checks=0
  const expiresAt=()=>new Date(Date.now()+90000).toISOString()
  const identity=()=>({login:"tester",platform,projects})
  await page.route("**/*",route=>{
    const req=route.request(),url=req.url()
    if(!url.startsWith(root))return route.abort()
    const path=new URL(url).pathname.slice("/admin/v1/".length)
    if(!url.startsWith(root+"admin/v1/"))return route.continue()
    if(path==="sso")return route.fulfill({json:{enabled:false}})
    if(path==="session"&&req.method()==="POST"){
      bootstraps++
      return route.fulfill({json:{id:String(bootstraps).repeat(48),identity:legacyLogin?undefined:identity(),expiresAt:expiresAt()}})
    }
    if(path==="session"&&req.method()==="DELETE"){
      assert.equal(req.headers().authorization,"Nexus "+String(bootstraps).repeat(48))
      revocations++
      return route.fulfill({status:failure?503:204})
    }
    if(path==="tenancy"){
      checks++
      return route.fulfill(failure?{status:503}:{json:identity(),headers:{"X-Nexus-Expires":expiresAt()}})
    }
    if(path==="account"){
      const view=new URL(url).searchParams.get("view")
      views.push(view)
      const json={profile:{nickname:"测试昵称"}}
      if(view==="devices")json.devices=[{browser:"Firefox",current_session:true}]
      if(view==="history")json.events=[{event:"LOGIN",login:"tester",browser:"Safari"}]
      return route.fulfill({json})
    }
    const policy={version:1,ack:1,seen:new Date().toISOString()}
    if(path==="projects/2")return route.fulfill({json:{live:true,policy,models:[],keys:[],usage:[],history:[{revision:1}],totals:{},
      ...(legacy?{}:{billingActive:false})}})
    if(path==="projects/2/pulse"){
      heartbeats++
      return route.fulfill({json:{policy,billingActive:false}})
    }
    if(path==="projects/2/platform"){
      platformReads++
      return route.fulfill({json:{admin:true,nodes:[],policy:{},budget:{},
        datasets:[{id:"run",total:43,created:"2025-01-01"}],
        scores:[{id:"run",category:"Java",model:"mock",total:43,correct:42}],decisions:[],sources:[],keys:[],
        prompts:[{version:1,body:"提示词示例",percent:100}]}})
    }
    if(path==="projects/2/platform/cases"){
      const params=Object.fromEntries(new URL(url).searchParams)
      sampleReads.push(params)
      const n=Number(params.page)
      return route.fulfill({headers:{"X-Nexus-Next":"s-"+n},json:Array.from({length:n<3?20:3},(_,i)=>({
        sample:(n-1)*20+i,question:params.category+" 题目 "+n+"-"+i,expected:"1",scores:i?'{"mock":true}':null,
      }))})
    }
    if(path==="projects/2/ops/billing/lines"){
      const params=Object.fromEntries(new URL(url).searchParams)
      lineReads.push(params)
      return route.fulfill({json:{rows:[{billed:"2025-01-01",model:params.filter+"-"+params.page,kind:"chat",
        status:"MATCH",estimate:1,usd:1}],more:params.page!=="3",next:"l-"+params.page}})
    }
    if(path==="projects/2/ops/billing"){
      const period={billed:"2025-01-01",exceptions:3,missing_invoice:2,differences:1,unresolved:6}
      return route.fulfill({json:{invoices:[],pending:[],anomalies:[],costs:[],daily:[],forecast:{},periods:[
        {...period,span:"day"},{...period,span:"week"},{...period,span:"day",billed:"2099-01-01"}]}})
    }
    if(path==="projects/2/ops/quality")return route.fulfill({json:{result:"{}",versions:[]}})
    if(path==="projects/2/governance/templates")return route.fulfill({json:[]})
    return route.fulfill({status:503})
  })
  const login=async()=>{
    await page.locator("#user").fill("tester")
    await page.locator("#password").fill("fixture")
    await page.locator("button[type=submit]").click()
    await page.getByRole("button",{name:"个人中心"}).waitFor()
  }
  const clean=async()=>assert(await page.evaluate(()=>!sessionStorage.getItem("nexus.session")&&!sessionStorage.getItem("nexus.project")))
  const logout=page.getByText("退出登录",{exact:true}).first()
  await page.goto(root)
  await login()
  assert.equal(checks,0)
  await page.getByRole("button",{name:"个人中心"}).click()
  await page.getByText("测试昵称",{exact:true}).first().waitFor()
  assert.deepEqual(views,["summary"])
  await page.getByRole("tab",{name:"在线设备"}).click()
  await page.getByText("当前会话",{exact:true}).waitFor()
  assert.deepEqual(views,["summary","devices"])
  await page.getByRole("tab",{name:"登录日志"}).click()
  await page.getByText("登录成功",{exact:true}).waitFor()
  assert.deepEqual(views,["summary","devices","history"])
  await page.keyboard.press("Escape")
  projects=[project(2)]
  await page.reload()
  await page.getByText(/测试 .*项目2/).first().waitFor()
  assert.equal(await page.evaluate(()=>sessionStorage.getItem("nexus.project")),"2")
  assert.equal(revocations,0)
  await page.evaluate(()=>location.hash="#/usage")
  await page.getByText("重新认证",{exact:true}).click()
  await login()
  assert.equal(new URL(page.url()).hash,"#/usage")
  assert.equal(await page.evaluate(()=>sessionStorage.getItem("nexus.project")),"2")
  failure=true
  await page.reload()
  await page.getByText(/暂时无法验证登录状态/).waitFor()
  failure=false
  await page.getByRole("button",{name:/^重\s*试$/}).click()
  await logout.waitFor()
  failure=true
  await logout.click()
  await page.getByRole("button",{name:"重试退出"}).waitFor()
  const last=checks
  await page.reload()
  await page.getByRole("button",{name:"重试退出"}).waitFor()
  await clean()
  assert.equal(checks,last)
  failure=false
  await page.evaluate(()=>window.dispatchEvent(new Event("online")))
  await page.locator("#password").waitFor()
  assert.equal(revocations,3)
  await login()
  projects=[]
  await page.reload()
  await page.locator("#password").waitFor()
  await clean()
  assert.equal(revocations,4)
  workspace=true
  projects=[project(2)]
  await page.goto(root+"#/usage")
  await login()
  await page.getByText(/当前为备用副本/).waitFor()
  await page.getByText(/暂无请求/).first().waitFor()
  assert.equal(heartbeats,0)
  const receipt="11111111-1111-4111-8111-111111111111"
  const usageRequest=page.waitForRequest(r=>new URL(r.url()).pathname.endsWith("/projects/2")&&new URL(r.url()).searchParams.get("trace")===receipt)
  await page.goto(root+"#/usage?project=2&trace="+receipt)
  await usageRequest
  await page.getByText(/匹配 0 条/).waitFor()
  const forbidden=[]
  page.on("request",r=>{if(r.url().includes("/projects/3"))forbidden.push(r.url())})
  await page.goto(root+"#/usage?project=3&trace="+receipt)
  await page.getByText("当前账号无权查看该项目的推理记录").waitFor()
  assert.deepEqual(forbidden,[])
  await page.goto(root+"#/usage")
  await page.getByText(/暂无请求/).first().waitFor()
  const operations=root+"admin/v1/projects/2/ops/live"
  await page.route(operations,route=>route.fulfill({status:429,headers:{"Retry-After":"3"}}),{times:1})
  await page.evaluate(()=>location.hash="#/")
  await page.getByText("请求过于频繁，请在 3 秒后重试。").waitFor()
  await page.route(operations,route=>route.fulfill({status:503}),{times:1})
  await page.getByRole("button",{name:/^重\s*试$/}).click()
  await page.getByText("管理服务暂不可用，请稍后重试。").waitFor()
  let release
  const blocked=new Promise(resolve=>{release=resolve})
  await page.route(operations,async route=>{await blocked;await route.fulfill({status:403})},{times:1})
  const reading=page.waitForRequest(operations)
  await page.getByRole("button",{name:/^重\s*试$/}).click()
  const pending=await reading
  const cancelled=page.waitForEvent("requestfailed",{predicate:req=>req===pending,timeout:3000})
  try{
    await page.evaluate(()=>location.hash="#/usage")
    await cancelled
  }finally{release()}
  await page.getByText(/暂无请求/).first().waitFor()
  console.log("PASS distinct 429 and 503 recovery and route GET cancellation")
  legacy=true
  await page.reload()
  await page.getByText(/当前为备用副本/).waitFor()
  assert.equal(heartbeats,1)
  legacy=false
  await page.evaluate(()=>location.hash="#/prompts")
  await page.getByText("当前账号没有此页面的项目权限").waitFor()
  assert.equal(platformReads,0)
  platform=true
  const refresh=async(count=1)=>{
    const checked=page.waitForResponse(r=>r.url()===root+"admin/v1/tenancy",{timeout:3000})
    await page.evaluate(n=>{const c=new BroadcastChannel("nexus.permissions");for(let i=0;i<n;i++)c.postMessage("refresh");c.close()},count)
    await checked
  }
  await refresh()
  await page.getByText("提示词对照",{exact:true}).waitFor()
  assert.equal(platformReads,1)
  await page.setViewportSize({width:1440,height:900})
  await page.evaluate(()=>location.hash="#/benchmark")
  await page.getByText("Java 题目 1-0",{exact:true}).waitFor()
  const samples=page.locator(".platform .ant-table-wrapper").filter({hasText:"题目 1-0"})
  await samples.locator(".ant-pagination-next").click()
  await page.getByText("Java 题目 2-0",{exact:true}).waitFor()
  assert.equal(sampleReads.at(-1).cursor,"s-1")
  await page.locator('.ant-select[aria-label="题目类别"] .ant-select-selector').click()
  await page.locator(".ant-select-item-option-content").filter({hasText:"语义缓存"}).first().click()
  await page.getByText("语义缓存 题目 1-0",{exact:true}).waitFor()
  assert.equal(sampleReads.at(-1).cursor,undefined)
  console.log("PASS evaluation seek and category reset")
  await page.evaluate(()=>location.hash="#/templates")
  await page.getByLabel("版本正文").fill("你好 {{topic}}")
  await page.getByText("模板编辑与预览",{exact:true}).waitFor()
  await page.reload()
  await page.getByLabel("版本正文").waitFor()
  const delayed=await pendingIdentity(page,root,identity())
  const beforeRefresh=checks
  platform=false
  projects=[{...project(2),permissions:["WORKSPACE","BILLING"]}]
  try{
    await refresh(5)
    await page.getByText("当前账号没有此页面的项目权限").waitFor({timeout:2500})
    assert.equal(checks,beforeRefresh+1)
  }finally{await delayed()}
  assert.notEqual(await page.evaluate(()=>sessionStorage.getItem("nexus.expires")),String(Date.parse("2099-01-01T00:00:00Z")))
  assert.equal(await page.getByLabel("版本正文").count(),0)
  await page.evaluate(()=>location.hash="#/billing")
  await page.getByText(/已结束账期有 3 个异常分组/).waitFor()
  await page.getByText(/缺供应商账单 2 组，金额不一致 1 组，待核请求 6 笔/).waitFor()
  await page.getByRole("button",{name:"查看明细"}).first().click()
  const dialog=page.getByRole("dialog")
  await dialog.getByText("ALL-1",{exact:true}).waitFor()
  for(const n of [2,3,2]){
    await dialog.getByRole("button",{name:lineReads.at(-1).page==="3"?"上一页":"下一页"}).click()
    await dialog.getByText("ALL-"+n,{exact:true}).waitFor()
    assert.equal(lineReads.at(-1).cursor,"l-"+(n-1))
  }
  await dialog.locator('.ant-select[aria-label="对账状态"] .ant-select-selector').click()
  await page.locator(".ant-select-item-option-content").filter({hasText:"仅异常"}).first().click()
  await dialog.getByText("EXCEPTION-1",{exact:true}).waitFor()
  assert.equal(lineReads.at(-1).cursor,undefined)
  await page.keyboard.press("Escape")
  await dialog.waitFor({state:"hidden"})
  console.log("PASS invoice cursor next, back, status reset")
  // 服务端拒绝业务读时立即复核身份，不能重复提交原操作，也不能沿用已撤销的权限。
  const previous=await pendingIdentity(page,root,identity())
  projects=[]
  let rejected=0
  await page.route("**/admin/v1/projects/2/ops/live",route=>{
    rejected++
    return route.fulfill({status:403})
  })
  await page.evaluate(()=>location.hash="#/")
  try{await page.locator("#password").waitFor({timeout:4500})}finally{await previous()}
  await clean()
  assert.equal(rejected,1)
  console.log("PASS delayed identity superseded on broadcast and 403, simultaneous hints coalesced")
  // 即使还没进入工作区，已签发的会话也必须完成清理。覆盖无有效项目和旧版身份查询失败。
  for(const legacy of [false,true]){
    legacyLogin=legacy
    failure=true
    const before=revocations,issued=bootstraps
    await page.locator("#user").fill("tester")
    await page.locator("#password").fill("fixture")
    await page.locator("button[type=submit]").click()
    await page.getByRole("button",{name:"重试退出"}).waitFor({timeout:4000})
    assert.equal(revocations,before+1)
    const prior=checks
    await page.reload()
    await page.getByRole("button",{name:"重试退出"}).waitFor()
    await clean()
    assert.equal(await page.evaluate(()=>sessionStorage.getItem("nexus.revoking")),String(issued+1).repeat(48))
    failure=false
    await page.getByRole("button",{name:"重试退出"}).click()
    await page.locator("#password").waitFor()
    assert.equal(bootstraps,issued+1)
    assert.equal(checks,prior)
    assert.equal(revocations,before+2)
    assert.equal(await page.evaluate(()=>sessionStorage.getItem("nexus.revoking")),null)
  }
  console.log("PASS unaccepted session cleanup survives failure and reload without another login")
  assert.deepEqual(errors,[])
  console.log("PASS permissions broadcast, role downgrade, closed billing days, immediate recheck on 403")
  console.log("PASS summary, devices, history, heartbeat compatibility, direct links and shared platform snapshot")
  console.log("PASS project fallback, expiry warning and reauthentication, outage recovery, pending logout reload, full revocation")
}finally{
  await browser.close()
  await server.close()
}
