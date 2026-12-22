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
  page.setDefaultTimeout(9000)
  const writes=[],errors=[]
  page.on("pageerror",e=>errors.push(e.name))
  const identity={login:"tester",platform:false,projects:[{id:1,name:"project",tenant:"lab",enabled:true,
    role:"ADMIN",title:"test",permissions:["WORKSPACE","RELEASE","MODEL_PUBLISH"]}]}
  const models=["stable","candidate"].map(model=>({model,id:model,provider:"mock",created:new Date().toISOString()}))
  let canary=false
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
    const active=canary?{...models[1],revision:2,baseline:1,percent:10,stable:"stable",stable_id:"stable"}
                        :{...models[0],revision:1}
    if(path==="projects/1")return route.fulfill({json:{live:false,enabled:"mock",models,history:[active],policy,
      usage:[],keys:[],totals:{},billingActive:false}})
    if(path==="projects/1/business-reviews")return route.fulfill({json:[
      {run:"run1",mode:"LIVE",decision:"HOLD",created:new Date().toISOString(),baseline:1,summary:"{}"},
      {run:"run2",mode:"SANDBOX",decision:"SANDBOX",created:new Date().toISOString(),baseline:1,summary:JSON.stringify({cases:50,passed:50,p95Ms:45,mrr:1,suite:{
        portfolio:{rag:50},quality:{recall3:1,mrr:1},delta:{reused:12},work:{reranks:10,embeddings:50},tasks:2,textCalls:2,
        operations:{apps:[{app:"客服",calls:2,tokens:30,p95Ms:40,usd:"0.001"}],usd:"0.001",usdPerTask:"0.0005",
          traces:["客服应用","分析应用"].map((app,i)=>({app,ms:45,calls:1,spans:[{app,step:"推理-"+i,start:0,ms:45,tokens:30,usd:"0.001"}]}))}}})}
    ]})
    if(path==="projects/1/pulse")return route.fulfill({json:{policy,billingActive:false}})
    return route.fulfill({status:404})
  })
  await page.goto(root+"#/models")
  await page.locator("#user").fill("tester")
  await page.locator("#password").fill("fixture")
  await page.locator("button[type=submit]").click()
  const button=name=>page.getByRole("button",{name,exact:true})
  await page.getByRole("button",{name:"个人中心"}).waitFor()
  await page.goto(root+"#/models")
  await button("导入业务评测").waitFor()
  await page.getByText(/最近一次评测被拦截/).waitFor()
  await page.getByText(/服务端评测历史/).click()
  await page.getByText(/50\/50 例/).waitFor()
  await button("查看明细").click()
  await page.getByText("推理-0",{exact:true}).waitFor()
  await page.setViewportSize({width:390,height:844})
  await button("分析应用").click()
  await page.getByText("推理-1",{exact:true}).waitFor()
  assert(await page.locator(".business-details").evaluate(el=>el.scrollWidth<=el.clientWidth))
  await page.keyboard.press("Escape")
  await page.setViewportSize({width:1230,height:850})
  const upload=async json=>page.locator('input[aria-label="业务评测 JSON"]').setInputFiles({
    name:"review.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(json))})
  const watch=text=>page.getByText(text,{exact:false}).first().waitFor()
  const sandbox={cases:5,passed:5,p95Ms:190,simulatedInputUnits:3500}
  await upload({decision:"SANDBOX",observations:{oracle:sandbox,candidate:sandbox}})
  await watch("隔离回放仅供调试")
  await watch("模拟输入 3500")
  assert(await button("灰度发布").isDisabled())
  const metrics={cases:5,calls:6,score:1,p95Ms:100,firstP95Ms:30,usdPerSuccess:"0.02"}
  const report={decision:"REVIEW",runId:crypto.randomUUID(),observations:{oracle:metrics,candidate:metrics},
    targets:{oracle:{project:1,revision:1,model:"stable"},candidate:{project:9,revision:2,model:"candidate"}}}
  await upload(report)
  await watch("项目、版本或候选模型不匹配")
  assert(await button("灰度发布").isDisabled())
  report.targets.candidate.project=1
  await upload(report)
  await watch("待人工复核")
  await button("灰度发布").click()
  await watch("按项目密钥灰度发布")
  await page.keyboard.press("Escape")
  canary=true
  await page.reload()
  await button("全量发布").waitFor()
  await page.setViewportSize({width:390,height:844})
  await upload({decision:"HOLD"})
  await watch("业务评测未通过")
  assert(await button("全量发布").isDisabled())
  assert(await button("回退到稳定版").isEnabled())
  await upload(report)
  await watch("待人工复核")
  assert(await button("全量发布").isEnabled())
  assert.deepEqual(errors,[])
  assert.deepEqual(writes,[])
  console.log("PASS 业务评测范围、候选限制、灰度、失败回退、文件不上传")
}finally{
  await browser.close()
  await server.close()
}
