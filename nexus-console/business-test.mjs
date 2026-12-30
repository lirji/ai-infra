// 仅访问临时构建。报告不上传，发布与回退均不发起真实写操作。
import {createHash} from "node:crypto"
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
  const parent=["authorization","tools","citations","egress","output"].map(k=>"["+k+"] "+k).join("\n")+"\n[instruction] 说明 {{team}}"
  const sha=s=>createHash("sha256").update(s).digest("hex")
  page.on("pageerror",e=>errors.push(e.name))
  const identity={login:"tester",platform:true,projects:[{id:1,name:"project",tenant:"lab",enabled:true,
    role:"ADMIN",title:"test",permissions:["QUALITY","WORKSPACE","RELEASE","MODEL_PUBLISH"]}]}
  const models=["stable","candidate"].map(model=>({model,id:model,provider:"mock",created:new Date().toISOString()}))
  let canary=false
  await page.route("**/*",route=>{
    const req=route.request(),url=req.url()
    if(!url.startsWith(root))return route.abort()
    if(!url.startsWith(root+"admin/v1/"))return route.continue()
    const path=new URL(url).pathname.slice("/admin/v1/".length)
    if(path==="projects/1/release-readiness"){
      const params=new URL(url).searchParams
      assert.equal(params.get("deployment"),"candidate")
      return route.fulfill({json:{schema:"release-readiness/1",project:1,expected:Number(params.get("expected")),
        deployment:"candidate",eligibleForReview:canary,checks:[{code:"SANDBOX_AGE",status:canary?"PASS":"HOLD"}]}})
    }
    if(path==="sso")return route.fulfill({json:{enabled:false}})
    if(path==="session"&&req.method()==="POST")return route.fulfill({json:{id:"1".repeat(48),identity}})
    if(req.method()!=="GET"){writes.push(path);return route.abort()}
    if(path==="tenancy")return route.fulfill({json:identity})
    const policy={version:1,ack:1,seen:new Date().toISOString()}
    const active=canary?{...models[1],revision:2,baseline:1,percent:10,stable:"stable",stable_id:"stable"}
                        :{...models[0],revision:1}
    if(path==="projects/1")return route.fulfill({json:{live:true,enabled:"mock",models,history:[active],policy,
      usage:[],keys:[],totals:{},billingActive:false}})
    if(path==="projects/1/platform")return route.fulfill({json:{admin:true,policy,budget:{},nodes:[],
      scores:[],datasets:[],keys:[],sources:[],prompts:[{version:1,body:parent,percent:100,created:new Date().toISOString()}],decisions:[]}})
    if(path==="projects/1/ops/quality")return route.fulfill({json:{result:"{}",versions:[],review:[
      {id:"r1",question:"合成退款题",score:0,note:"未命中",judge_a:0,judge_b:1}]}})
    if(path==="projects/1/ops/lab")return route.fulfill({json:{questions:[],jobs:[],groups:[],sync:[]}})
    if(path==="projects/1/business-reviews")return route.fulfill({json:[
      {run:"run1",mode:"LIVE",decision:"HOLD",created:new Date().toISOString(),baseline:1,summary:"{}"},
      {run:"run2",mode:"SANDBOX",decision:"SANDBOX",created:new Date().toISOString(),baseline:1,summary:JSON.stringify({cases:50,passed:50,p95Ms:45,mrr:1,suite:{
        portfolio:{rag:50},quality:{recall3:1,mrr:1},delta:{reused:12},work:{reranks:10,embeddings:50},tasks:2,textCalls:2,
        operations:{distribution:{user:{count:2,total:"0.001",peak:"0.0006"}},apps:[{app:"客服",calls:2,tokens:30,p95Ms:40,usd:"0.001"}],usd:"0.001",usdPerTask:"0.0005",
          toolCalls:1,traces:["客服应用","分析应用"].map((app,i)=>({app,ms:45,calls:1,spans:[{app,step:"推理-"+i,start:0,ms:45,queueMs:2,firstMs:6,tokens:30,usd:"0.001"},...(i?[{app,step:"order_query",status:404,storeMs:1.25,start:10,ms:3,tokens:0,usd:"0"}]:[])]}))}}})}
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
  // 搜索沿用可见菜单，账户即使是平台管理员也不能借搜索进入未授权的费用页。
  await page.keyboard.press("Control+k")
  const search=page.getByLabel("搜索功能或分组")
  await page.locator('input[aria-label="搜索功能或分组"]:focus').waitFor()
  await search.fill("费用对账")
  await page.getByText("没有匹配的功能").waitFor()
  await search.press("Escape")
  await page.locator('nav a[aria-current="page"]').waitFor()
  await page.getByText(/历史记录中有评测被拦截/).waitFor()
  await page.getByText(/服务端评测历史/).click()
  await page.getByText(/50\/50 例/).waitFor()
  await button("查看明细").click()
  await page.getByText("推理-0",{exact:true}).waitFor()
  await page.setViewportSize({width:390,height:844})
  await button("分析应用").click()
  await page.getByText("推理-1",{exact:true}).waitFor()
  await page.getByText(/HTTP 404.*数据库读取与映射 1[.]25 ms/).waitFor()
  await page.getByText(/排队 2 ms/).waitFor()
  await page.getByText("各维度模拟费用分布").click()
  await page.getByText(/单组最高/).waitFor()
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
  await page.getByText("隔离评测缺失或超过 26 小时").waitFor()
  if(process.env.NEXUS_SCREENSHOT)await page.locator(".ant-modal-content").screenshot({path:process.env.NEXUS_SCREENSHOT+"-desktop.png"})
  await page.keyboard.press("Escape")
  canary=true
  await page.reload()
  await button("全量发布").waitFor()
  await page.getByText("候选评测通过，提交时将再次核对").waitFor()
  if(process.env.NEXUS_SCREENSHOT){
    await page.setViewportSize({width:390,height:844})
    await page.getByText("候选评测通过，提交时将再次核对").scrollIntoViewIfNeeded()
    await page.screenshot({path:process.env.NEXUS_SCREENSHOT+"-mobile.png"})
  }
  await page.setViewportSize({width:390,height:844})
  await upload({decision:"HOLD"})
  await watch("业务评测未通过")
  assert(await button("全量发布").isDisabled())
  assert(await button("回退到稳定版").isEnabled())
  await upload(report)
  await watch("待人工复核")
  assert(await button("全量发布").isEnabled())
  await page.goto(root+"#/prompts")
  await page.getByText("用变量生成草稿").click()
  await page.getByLabel("模板正文").fill("欢迎 {{team}}，{{team}}")
  assert(await button("应用到发布正文").isDisabled())
  await page.getByLabel("team",{exact:true}).fill("{{nested}}")
  assert(await button("应用到发布正文").isDisabled())
  await page.getByLabel("team",{exact:true}).fill("服务组")
  await button("应用到发布正文").click()
  assert.equal(await page.getByPlaceholder("输入系统提示词").inputValue(),"欢迎 服务组，服务组")
  const body=parent.replace("说明","标明金额和币种")
  const packet={schema:"expansion-result/1",kind:"prompt-draft/1",project:1,releaseAllowed:false,decision:"HOLD",
    result:{state:"DRAFT",decision:"HOLD",revision:1,parent:sha(parent),selected:sha(body),body}}
  await page.getByText("导入实验草稿",{exact:true}).click()
  const load=async content=>page.getByLabel("实验草稿文件").setInputFiles({name:"draft.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(content))})
  await load({...packet,project:2})
  await page.getByText(/无法导入/).waitFor()
  assert.equal(await page.getByLabel("模板正文").inputValue(),"欢迎 {{team}}，{{team}}")
  const tampered=body.replace("[tools] tools","[tools] forged")
  await load({...packet,result:{...packet.result,body:tampered,selected:sha(tampered)}})
  await page.getByText(/无法导入/).waitFor()
  assert.equal(await button("载入编辑模板").count(),0)
  await load(packet)
  await button("载入编辑模板").waitFor()
  for(const width of [1230,768,390]){
    await page.setViewportSize({width,height:900})
    const panel=page.locator(".prompt-draft")
    await panel.scrollIntoViewIfNeeded()
    assert(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth+1))
    if(process.env.NEXUS_DRAFT_SCENES)await panel.screenshot({path:process.env.NEXUS_DRAFT_SCENES+"-"+width+".png"})
  }
  await page.setViewportSize({width:1230,height:850})
  await button("载入编辑模板").focus()
  await page.keyboard.press("Enter")
  assert.equal(await page.getByLabel("模板正文").inputValue(),body)
  assert.equal(await page.getByLabel("team",{exact:true}).inputValue(),"")
  assert.equal(await page.getByPlaceholder("输入系统提示词").inputValue(),"欢迎 服务组，服务组")
  await button("载入旧版").click()
  assert.equal(await page.getByPlaceholder("输入系统提示词").inputValue(),parent)
  await page.goto(root+"#/benchmark")
  await page.getByText("已完成的终评").click()
  await button("加入回归").click()
  await page.getByText("纳入公开回归题库").waitFor()
  assert(await button("保存到题库").isDisabled())
  await page.keyboard.press("Escape")
  await page.goto(root+"#/developer")
  await page.locator(".ant-select[aria-label=示例语言] .ant-select-selector").click()
  await page.locator(".ant-select-item-option").getByText("Java 21").click()
  const snippet=await page.locator("pre").filter({hasText:"class NexusExample"}).innerText()
  assert(snippet.includes('System.getenv("NEXUS_KEY")') && snippet.includes("Idempotency-Key"))
  assert.deepEqual(errors,[])
  assert.deepEqual(writes,[])
  console.log("PASS 业务评测范围、候选限制、灰度、失败回退、文件不上传")
}finally{
  await browser.close()
  await server.close()
}
