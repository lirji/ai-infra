// 仅访问临时构建。评审和发布请求均被拦截，只核对提交内容。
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
    role:"ADMIN",title:"test",permissions:["QUALITY","WORKSPACE","RELEASE","MODEL_PUBLISH"]}]}
  const models=["stable","candidate"].map(model=>({model,id:model,provider:"mock",created:new Date().toISOString()}))
  const id="00000000-0000-4000-8000-000000000001"
  const proof={kind:"MODEL",fingerprint:"1".repeat(64),targetDigest:"a".repeat(64),scopeDigest:"e".repeat(64),
    evaluation:"b".repeat(64),generation:2,cases:42,percent:100,routeRevision:1,promptVersion:0,policyVersion:3,
    expires:Math.floor(Date.now()/1000)+3600}
  let canary=false
  await page.route("**/*",route=>{
    const req=route.request(),url=req.url()
    if(!url.startsWith(root))return route.abort()
    if(!url.startsWith(root+"admin/v1/"))return route.continue()
    const path=new URL(url).pathname.slice("/admin/v1/".length)
    if(path==="projects/1/impacts/"+id)return route.fulfill({json:proof})
    if(req.method()==="POST"&&[ "projects/1/impacts/"+id+"/review","projects/1/platform/prompt"].includes(path)){
      writes.push(req.postDataJSON())
      return route.fulfill({json:{}})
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
      scores:[],datasets:[],keys:[],sources:[],prompts:[],decisions:[]}})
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
  async function openReview(){
    await page.locator(".impact-review summary").click()
    await page.getByLabel("影响评审编号").fill(id)
    await button("核对评审").click()
    await button("同意评审").waitFor()
  }
  await openReview()
  for(const width of [1360,390]){
    await page.setViewportSize({width,height:920})
    const panel=page.locator(".impact-review")
    if(process.env.NEXUS_SCREENSHOT)await panel.screenshot({path:process.env.NEXUS_SCREENSHOT+"-"+width+".png"})
    assert(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth))
  }
  await button("同意评审").click()
  await page.locator(".ant-popconfirm .ant-btn-primary").click()
  await page.getByText(/已记录本人同意/).waitFor()
  assert.deepEqual(writes,[{approved:true,fingerprint:proof.fingerprint}])
  await button("关联本次发布").click()
  await page.getByText(/已关联/).waitFor()
  await page.getByLabel("影响评审编号").fill(id.slice(0,-1))
  assert.equal(await button("同意评审").count(),0)
  assert(await button("核对评审").isDisabled())
  proof.kind="PROMPT"
  await page.goto(root+"#/prompts")
  await openReview()
  await button("关联本次发布").click()
  await page.getByPlaceholder("输入系统提示词").fill("测试草稿")
  await button("发布 v1").click()
  await page.getByText("已保存，网关将在下一轮同步").waitFor()
  assert.deepEqual(writes[1],{version:0,body:"测试草稿",percent:100,impactId:id})
  assert.equal(writes.length,2)
  assert.deepEqual(errors,[])
  console.log("PASS impact review, narrow layout, confirmed vote, stale input and bound prompt release")
}finally{
  await browser.close()
  await server.close()
}
