// 仅访问临时构建。报告不上传，发布与回退均不发起真实写操作。
import {preview} from "vite"
import {chromium} from "playwright"
import assert from "node:assert/strict"

const server=await preview({configFile:false,build:{outDir:process.env.NEXUS_TEST_SITE??"dist"},
  preview:{host:"127.0.0.1",port:0}})
const root="http://127.0.0.1:"+server.httpServer.address().port+"/"
const browser=await chromium.launch({channel:process.env.NEXUS_TEST_BROWSER==="bundled"?undefined:"chrome",headless:true})
try{
  const page=await browser.newPage({viewport:{width:1230,height:850}})
  page.setDefaultTimeout(15000)
  const writes=[],errors=[]
  page.on("pageerror",e=>errors.push(e.name))
  const identity={login:"tester",platform:true,projects:[{id:1,name:"project",tenant:"lab",enabled:true,
    role:"ADMIN",title:"test",permissions:["BILLING","QUALITY","WORKSPACE","RELEASE","MODEL_PUBLISH"]}]}
  identity.projects.push({...identity.projects[0],id:2,tenant:"other",name:"second"})
  let late,revoked=false
  await page.route("**/*",route=>{
    const req=route.request(),url=req.url()
    if(!url.startsWith(root))return route.abort()
    if(!url.startsWith(root+"admin/v1/"))return route.continue()
    const path=new URL(url).pathname.slice("/admin/v1/".length)
    if(path==="sso")return route.fulfill({json:{enabled:false}})
    if(path==="session"&&req.method()==="POST")return route.fulfill({json:{id:"1".repeat(48),identity}})
    if(req.method()!=="GET"){writes.push(path);return route.abort()}
    if(path==="tenancy")return route.fulfill({json:identity})
    const policy={version:1,ack:1,seen:new Date().toISOString()}
    if(path==="projects/1"||path==="projects/2")return route.fulfill({json:{live:true,enabled:"mock",models:[{id:"a",model:"a",provider:"mock"}],history:[{id:"a",model:"a",revision:1}],policy,usage:[],keys:[],totals:{},billingActive:false}})
    if(path==="projects/1/tasks"&&new URL(url).searchParams.get("taskRef")==="late"){
      late=route
      return
    }
    if(path==="projects/1/tasks")return route.fulfill({json:{items:[{taskId:"42",taskRef:"t42",app:"support",
      businessState:"OPEN",revision:7,stepCount:2,assisted:null,complete:false}]}})
    if(path==="projects/1/tasks/42/steps"){
      if(revoked)return route.fulfill({status:403})
      if(new URL(url).searchParams.get("cursor")==="next")return route.fulfill({json:{revision:7,items:[
        {runRef:"run-42",stepRef:"verify",kind:"CHECK",state:"SUCCEEDED",startedAt:3,finishedAt:8,attempt:1,refs:{}}]}})
      return route.fulfill({json:{revision:7,nextCursor:"next",items:[{runRef:"run-42",stepRef:"generate",kind:"INFERENCE",state:"SUCCEEDED",
        startedAt:2,finishedAt:4,attempt:1,refs:{delivery:"NOT_DELIVERED",policyVersion:"returns-v2"}}]}})
    }
    if(path==="projects/1/ops/billing")return route.fulfill({json:{invoices:[],costs:[],pending:[],anomalies:[],daily:[],periods:[]}})
    if(path==="projects/1/ops/billing/task-costs/value"){
      const params=new URL(url).searchParams
      assert.equal(params.get("start"),"1798761600")
      assert.equal(params.get("end"),"1798848000")
      if(params.get("app")==="accounted")return route.fulfill({json:{decision:"REVIEW",revision:4,reasonCodes:[],
        cutoff:1798848000,knownUsd:"0.024",usdPerSolved:"0.012",usdPerAiOnly:"0.024",roi:"0.25",
        counts:{tasks:4,aiOnly:1,assistedSolved:1,unknown:0},
        economics:{costPerResolutionUsd:"3.42",aiOnlyRate:"0.25",reopenRate:"0.5",severePerThousand:"0"}}})
      if(params.get("app")!=="support")return route.fulfill({status:403})
      return route.fulfill({json:{decision:"HOLD",reasonCodes:["HANDLING_GAP"],revision:3,cutoff:1798848000,
        knownUsd:"0.024",usdPerSolved:"0.012",usdPerAiOnly:null,roi:null,
        counts:{tasks:4,aiOnly:0,assistedSolved:1,unknown:4}}})
    }
    if(path==="projects/1/ops/lab")return route.fulfill({json:{questions:[],jobs:[],groups:[],sync:[]}})
    if(path==="projects/1/pulse")return route.fulfill({json:{policy,billingActive:false}})
    return route.fulfill({status:404})
  })
  await page.goto(root+"#/billing")
  await page.locator("#user").fill("tester")
  await page.locator("#password").fill("fixture")
  await page.locator("button[type=submit]").click()
  const button=name=>page.getByRole("button",{name,exact:true})
  await page.getByRole("button",{name:"个人中心"}).waitFor()
  await page.goto(root+"#/billing")
  await button("核算工单费用").click()
  const dialog=page.getByRole("dialog")
  await dialog.getByLabel("应用代号").fill("support")
  await dialog.getByLabel("起始日").fill("2027-01-01")
  await dialog.getByLabel("结束日").fill("2027-01-01")
  await button("查询工单费用").click()
  await dialog.getByText("人工记录不完整").waitFor()
  await dialog.getByText("0.024 USD").waitFor()
  for(const width of [1230,390]){
    await page.setViewportSize({width,height:1350})
    await page.waitForFunction(n=>document.querySelectorAll("[role=dialog] .ant-descriptions-row").length===n,width===390?8:4)
    assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1))
    if(process.env.TASK_TEST_DIR)await dialog.screenshot({path:process.env.TASK_TEST_DIR+"/task-"+width+".png"})
  }
  await dialog.getByLabel("应用代号").fill("accounted")
  await button("查询工单费用").click()
  await dialog.getByText("3.42 USD").waitFor()
  await dialog.getByText("50.00%").waitFor()
  assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1))
  if(process.env.TASK_TEST_DIR)await dialog.screenshot({path:process.env.TASK_TEST_DIR+"/economics.png"})
  await dialog.getByLabel("应用代号").fill("other")
  assert.equal(await dialog.getByText("0.024 USD").count(),0)
  await button("查询工单费用").click()
  await dialog.getByText("当前账号无权查看该应用的工单费用。").waitFor()
  await page.keyboard.press("Escape")
  await dialog.waitFor({state:"hidden"})
  await page.goto(root+"#/usage")
  await button("查看工单步骤").click()
  await dialog.getByLabel("应用代号").fill("support")
  await dialog.getByLabel("工单引用").fill("t42")
  await button("查询执行记录").click()
  await dialog.getByText("交付状态 · 未交付").waitFor()
  await dialog.getByText("处理中",{exact:true}).waitFor()
  assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1))
  if(process.env.TASK_TEST_DIR)await dialog.screenshot({path:process.env.TASK_TEST_DIR+"/timeline.png"})
  await dialog.getByText("已显示 1 / 2 步").waitFor()
  await dialog.getByText(/加载完全部步骤后计算跨度/).waitFor()
  await button("加载更多步骤").click()
  await dialog.getByText("校验 · verify").waitFor()
  await dialog.getByText(/跨度 6 秒/).waitFor()
  if(process.env.TASK_TEST_DIR)await dialog.screenshot({path:process.env.TASK_TEST_DIR+"/parallel.png"})
  assert.equal(await button("加载更多步骤").count(),0)
  await dialog.getByLabel("工单引用").fill("t43")
  assert.equal(await dialog.getByText("交付状态 · 未交付").count(),0)
  async function delayRead(){
    late=undefined
    await dialog.getByLabel("工单引用").fill("late")
    await button("查询执行记录").click()
    for(let i=0;i<100&&!late;i++)await page.waitForTimeout(20)
    assert(late)
  }
  const resume=()=>late.fulfill({json:{items:[{taskId:"42",taskRef:"late",app:"support",
      businessState:"OPEN",revision:7,stepCount:2,assisted:null,complete:false}]}})
  await delayRead()
  await dialog.getByLabel("工单引用").fill("t42")
  await button("查询执行记录").click()
  await dialog.getByText("已显示 1 / 2 步").waitFor()
  await resume()
  revoked=true
  await button("加载更多步骤").click()
  await dialog.getByText("当前账号无权查看该应用的工单。").waitFor()
  assert.equal(await dialog.getByText("交付状态 · 未交付").count(),0)
  assert.equal(await dialog.getByText("late",{exact:true}).count(),0)
  await delayRead()
  const switched=page.waitForResponse(r=>new URL(r.url()).pathname==="/admin/v1/projects/2")
  await page.goto(root+"#/usage?project=2")
  await switched
  await dialog.waitFor({state:"hidden"})
  await button("查看工单步骤").click()
  assert.equal(await dialog.getByLabel("工单引用").inputValue(),"")
  await resume()
  assert.equal(await page.getByText("late",{exact:true}).count(),0)
  assert.deepEqual(errors,[])
  assert.deepEqual(writes,[])
  console.log("PASS 财务核算日期、资料缺口、越权与窄屏")
}finally{
  await browser.close()
  await server.close()
}
