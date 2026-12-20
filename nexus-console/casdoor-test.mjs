import { chromium } from "playwright";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";

const browser = await chromium.launch({channel:"chrome",headless:true});
const ctx = await browser.newContext({locale:"en-US"});
const page = await ctx.newPage();
const roots = [19104,19204].map(p => "http://127.0.0.1:"+p+"/");
const issuer = "http://127.0.0.1:18190";
const secret = name => readFileSync(new URL("../.local/nexus-sso/"+name, import.meta.url),"utf8").trim();
page.setDefaultTimeout(12000);
let loginCount = 0;
assert(process.env.ADMIN_PASSWORD && process.env.TEAM_PASSWORD);
const basic = name => "Basic " + Buffer.from(name+":"+process.env[name.toUpperCase()+"_PASSWORD"]).toString("base64");
page.on("response",response=>{
  let {origin,pathname}=new URL(response.url());
  if (pathname === "/api/login" && response.request().method()==="POST" && JSON.parse(response.request().postData() || "{}").password) loginCount++;
  if (["/admin/v1/sso","/admin/v1/session","/api/login","/api/login/oauth/access_token"].includes(pathname))
    console.log(origin,pathname,response.status());
});
try {
  await page.goto(roots[0]);
  await page.locator("#username").waitFor();
  const url = new URL(page.url());
  assert.equal(url.origin,issuer);
  assert.equal(url.searchParams.get("code_challenge_method"),"S256");
  await page.locator("#username").fill("nexus-viewer");
  await page.locator("#password").fill(secret("viewer.password"));
  await page.getByRole("button",{name:"Sign In",exact:true}).click();
  for (const root of roots) {
    if(root!==roots[0]) await page.goto(root);
    await page.getByText("运行只读",{exact:true}).waitFor();
    assert.equal(page.url().split("#")[0],root);
    await page.reload();
    await page.getByText("运行只读",{exact:true}).waitFor();
    const sid=await page.evaluate(()=>sessionStorage.getItem("nexus.session"));
    const headers={Authorization:"Nexus "+sid,"X-Nexus":"console"};
    const api=root+"admin/v1/";
    const identity=await (await ctx.request.get(api+"tenancy",{headers})).json();
    assert.equal(identity.platform,false);
    assert.equal(identity.projects.length,1);
    const project=identity.projects[0];
    assert.equal(project.tenant,"nexus-sso");
    assert.deepEqual(project.permissions,["MONITOR"]);
    assert.equal((await ctx.request.get(api+"projects/1/overview",{headers})).status(),403);
    assert.equal((await ctx.request.get(api+"projects/"+project.id+"/overview",{headers})).status(),200);
    const cookies=await ctx.cookies(api+"tenancy");
    const paired=cookies.find(c=>c.name==="nexus_sid_"+sid);
    assert(paired?.httpOnly);
    const logout=page.waitForResponse(r=>r.url()===api+"session" && r.request().method()==="DELETE");
    await page.getByText("退出登录",{exact:true}).first().click();
    await page.getByText("使用 Casdoor 登录",{exact:true}).waitFor();
    assert.equal((await logout).status(),204);
    const replay=await fetch(api+"tenancy",{headers:{...headers,Cookie:paired.name+"="+paired.value}});
    assert.equal(replay.status,401);
    await page.reload();
    await page.getByText("使用 Casdoor 登录",{exact:true}).waitFor();
    assert.equal(await page.locator('input[type="password"]').count(),0);
    console.log(root,"PASS scoped session, project isolation and logout");
  }
  // 在独立移动端上下文中阻断签发方，仅管理员可走应急入口。
  for (const root of roots) {
    const api=root+"admin/v1/";
    const denied=await fetch(api+"tenancy",{headers:{Authorization:basic("team")}});
    assert.equal(denied.status,401);
    const info=await (await fetch(api+"tenancy/nexus-sso",{headers:{Authorization:basic("admin")}})).json();
    assert(info.casdoor && info.centralMonitor);
    const mobile=await browser.newPage({viewport:{width:390,height:844}});
    mobile.setDefaultTimeout(15000);
    await mobile.route(issuer+"/**",r=>r.abort());
    await mobile.goto(root);
    await mobile.getByText(/企业登录未完成/).waitFor();
    assert.equal(await mobile.locator('input[type="password"]').count(),0);
    await mobile.getByText("应急管理员登录").click();
    const username=mobile.locator("input#user");
    assert.equal(await username.inputValue(),"admin");
    assert(await username.evaluate(el=>el.readOnly));
    await mobile.locator('input[type="password"]').fill(process.env.ADMIN_PASSWORD);
    const created=mobile.waitForResponse(r=>r.url()===api+"session?bootstrap=true");
    await mobile.locator("button[type=submit]").click();
    const session=await (await created).json();
    assert(session.identity.platform);
    await mobile.reload();
    await mobile.getByText("退出登录",{exact:true}).first().waitFor({state:"attached"});
    const removed=await mobile.request.delete(api+"session",{headers:{"X-Nexus":"console",Authorization:"Nexus "+session.id}});
    assert.equal(removed.status(),204);
    await mobile.close();
    console.log(root,"PASS Basic denial and mobile emergency admin with issuer blocked");
  }
  assert.equal(loginCount,1);
} catch(e) {
  console.log(new URL(page.url()).origin, new URL(page.url()).pathname, e.name);
  console.log(e.stack?.split("\n").filter(line=>line.includes("casdoor-test.mjs")).join("\n"));
  process.exitCode = 1;
} finally { await browser.close(); }
