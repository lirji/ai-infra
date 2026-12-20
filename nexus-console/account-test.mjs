// 在随机回环端口使用构建产物，只模拟后端响应，禁止连接真实身份服务。
import {preview} from "vite"
import {chromium} from "playwright"
import assert from "node:assert/strict"

const server=await preview({configFile:false,preview:{host:"127.0.0.1",port:0}})
const root="http://127.0.0.1:"+server.httpServer.address().port+"/"
const browser=await chromium.launch({channel:process.env.NEXUS_TEST_BROWSER==="bundled"?undefined:"chrome",headless:true})
try{
  const page=await browser.newPage({viewport:{width:390,height:844}})
  const errors=[]
  page.on("pageerror",e=>errors.push(e.name))
  page.setDefaultTimeout(17000)
  const project=id=>({id,enabled:true,name:"项目"+id,title:"测试",role:"VIEWER",tenant:"lab",permissions:["MONITOR"]})
  let projects=[project(1),project(2)],failure=false,revocations=0,bootstraps=0,checks=0
  const expiresAt=()=>new Date(Date.now()+90000).toISOString()
  const identity=()=>({login:"tester",platform:false,projects})
  await page.route("**/*",route=>{
    const req=route.request(),url=req.url()
    if(!url.startsWith(root))return route.abort()
    const path=new URL(url).pathname.slice("/admin/v1/".length)
    if(!url.startsWith(root+"admin/v1/"))return route.continue()
    if(path==="sso")return route.fulfill({json:{enabled:false}})
    if(path==="session"&&req.method()==="POST"){
      bootstraps++
      return route.fulfill({json:{id:String(bootstraps).repeat(48),identity:identity(),expiresAt:expiresAt()}})
    }
    if(path==="session"&&req.method()==="DELETE"){
      revocations++
      return route.fulfill({status:failure?503:204})
    }
    if(path==="tenancy"){
      checks++
      return route.fulfill(failure?{status:503}:{json:identity(),headers:{"X-Nexus-Expires":expiresAt()}})
    }
    if(path==="account")return route.fulfill({json:{profile:{},events:[],devices:[]}})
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
  assert.deepEqual(errors,[])
  console.log("PASS project fallback, expiry warning and reauthentication, outage recovery, pending logout reload, full revocation")
}finally{
  await browser.close()
  await server.close()
}
