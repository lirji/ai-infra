import { localSessionCleanup } from "./local-session-cleanup.mjs";
import { chromium } from "playwright";
import { existsSync, readFileSync } from "node:fs";
import assert from "node:assert/strict";

const browser = await chromium.launch({channel:process.env.NEXUS_TEST_BROWSER==="bundled"?undefined:"chrome",headless:true});
const closeBrowser=localSessionCleanup(browser);
const ctx = await browser.newContext({locale:"en-US"});
const page = await ctx.newPage();
const roots = [19104,19204].map(p => "http://127.0.0.1:"+p+"/");
const issuer = "http://127.0.0.1:18190";
const secret = name => readFileSync(new URL("../.local/nexus-sso/"+name, import.meta.url),"utf8").trim();
ctx.setDefaultTimeout(25000);
let loginCount = 0;
assert(process.env.ADMIN_PASSWORD && process.env.TEAM_PASSWORD);
const basic = name => "Basic " + Buffer.from(name+":"+process.env[name.toUpperCase()+"_PASSWORD"]).toString("base64");
ctx.on("response",response=>{
  let {origin,pathname}=new URL(response.url());
  if (pathname === "/api/login" && response.request().method()==="POST" && JSON.parse(response.request().postData() || "{}").password) loginCount++;
  if (["/admin/v1/sso","/admin/v1/session","/api/login","/api/login/oauth/access_token"].includes(pathname))
    console.log(origin,pathname,response.status());
});
try {
  const signIn = async (user,password) => {
    const username=page.locator("#username");
    await username.waitFor();
    const url=new URL(page.url());
    assert.equal(url.origin,issuer);
    assert.equal(url.searchParams.get("code_challenge_method"),"S256");
    assert.equal(await username.inputValue(),"");
    assert.equal((await page.locator("#password").inputValue()).length,0);
    await username.fill(user);
    await page.locator("#password").fill(secret(password));
    await page.getByRole("button",{name:"Sign In",exact:true}).click();
  };
  const live = p => p.getByText("运行只读",{exact:true});
  const login = p => p.getByText("使用 Casdoor 登录",{exact:true});
  const logout = p => p.getByText("退出登录",{exact:true}).first();
  const session = async (p,root) => {
    const sid=await p.evaluate(()=>sessionStorage.getItem("nexus.session"));
    assert(sid);
    const api=root+"admin/v1/";
    const headers={Authorization:"Nexus "+sid,"X-Nexus":"console"};
    const paired=(await ctx.cookies(api+"tenancy")).find(c=>c.name==="nexus_sid_"+sid);
    assert(paired?.httpOnly);
    return {api,headers,paired};
  };
  const replay = async ({api,headers,paired}) => {
    const old=await fetch(api+"tenancy",{headers:{...headers,Cookie:paired.name+"="+paired.value}});
    assert.equal(old.status,401);
  };
  await page.goto(roots[0]);
  await signIn("nexus-viewer","viewer.password");
  await live(page).waitFor();
  const tabs=[page,await ctx.newPage(),await ctx.newPage()];
  const sessions=[];
  for(const [i,tab] of tabs.entries()) {
    const root=roots[i%2];
    if(i)await tab.goto(root+(i%2?"?standby=1":""));
    await live(tab).waitFor();
    // 使用页面刷新产生的真实权限响应，避免额外发起同一监控查询挤占并发槽位。
    const refreshed=tab.waitForResponse(r=>r.url()===root+"admin/v1/tenancy"&&r.status()===200);
    await tab.reload();
    await live(tab).waitFor();
    const current=await session(tab,root);
    sessions.push(current);
    const {api,headers}=current;
    const identity=await (await refreshed).json();
    assert.equal(identity.platform,false);
    assert.equal(identity.projects.length,1);
    const project=identity.projects[0];
    assert.equal(project.tenant,"nexus-sso");
    assert.deepEqual(project.permissions,["MONITOR"]);
    if(i<2){
      assert.equal((await ctx.request.get(api+"projects/1/overview",{headers})).status(),403);
      assert.equal((await ctx.request.get(api+"projects/"+project.id+"/overview",{headers})).status(),200);
    }
    await tab.evaluate(()=>{
      sessionStorage.setItem("incident/test","1");
      sessionStorage.setItem("oidc.test","test");
      localStorage.setItem("nexus.layout.test","test");
      localStorage.setItem("ops.dark","1");
      localStorage.setItem("unrelated","keep");
    });
  }
  await page.getByRole("button",{name:"个人中心"}).click();
  const drawer=page.getByRole("dialog",{name:"个人中心"});
  await drawer.getByText("绑定验证器 MFA").waitFor();
  assert.equal(await drawer.getByText("全站审计").count(),0);
  await drawer.getByRole("tab",{name:"在线设备"}).click();
  await drawer.getByText("当前会话").waitFor();
  await drawer.getByRole("tab",{name:"登录日志"}).click();
  await drawer.getByText("登录成功").first().waitFor();
  await page.keyboard.press("Escape");
  await drawer.waitFor({state:"hidden"});
  assert.equal(loginCount,1);
  const deleted=page.waitForResponse(r=>r.url()===sessions[0].api+"session"&&r.request().method()==="DELETE");
  const central=page.waitForResponse(r=>r.url()===issuer+"/api/logout"&&r.request().method()==="POST");
  await logout(page).click();
  assert.equal((await deleted).status(),204);
  assert.equal((await (await central).json()).status,"ok");
  for(const [i,tab] of tabs.entries()){
    await login(tab).waitFor();
    assert(await tab.evaluate(()=>!Object.keys(sessionStorage).some(k=>/^(nexus[.]|incident[/]|oidc[.])/.test(k)) &&
      !localStorage.getItem("ops.dark")&&!localStorage.getItem("nexus.layout.test")&&localStorage.getItem("unrelated")==="keep"));
    await replay(sessions[i]);
    await tab.reload();
    await login(tab).waitFor();
    if(i)await tab.close();
  }
  assert(!(await ctx.cookies()).some(c=>c.name.startsWith("nexus_sid_")));
  console.log("PASS three tabs, both consoles, local cleanup, replay denial and refresh");

  // 同一浏览器切换为管理员，退出时模拟 Casdoor 不可用，未确认之前禁止自动重入。
  await login(page).click();
  const provisioned=existsSync(new URL("../.local/nexus-sso/platform.ready",import.meta.url));
  if(provisioned){
    await signIn("nexus-admin","platform.password");
    await page.getByText("平台管理员",{exact:true}).first().waitFor();
    await page.getByRole("button",{name:"租户与权限"}).waitFor();
    await page.locator('nav a[href="#/health"]').click();
    await page.getByText("故障排查",{exact:true}).waitFor();
  }else{
    await signIn("nexus-viewer","viewer.password");
    await live(page).waitFor();
  }
  const second=await session(page,roots[0]);
  await page.route(issuer+"/api/logout",r=>r.abort(),{times:1});
  await logout(page).click();
  const retry=page.getByRole("button",{name:"重试退出"});
  await retry.waitFor();
  await replay(second);
  if(provisioned)await page.goBack();
  await retry.waitFor();
  assert.equal(await page.getByText("平台管理员",{exact:true}).count(),0);
  await page.goto(roots[1]+"?standby=1");
  await retry.waitFor();
  assert.equal(await login(page).count(),0);
  await retry.click();
  await login(page).waitFor();
  await page.reload();
  // 授权码已成功交换，但控制台尚未建立会话。只能由用户发起新授权，不能重放令牌。
  const bootstrap=roots[1]+"admin/v1/session?bootstrap=true";
  let attempts=0;
  await page.route(bootstrap,r=>++attempts===1?r.fulfill({status:503}):r.continue());
  await login(page).click();
  await signIn("nexus-viewer","viewer.password");
  await page.getByText(/控制台暂时无法建立会话/).waitFor();
  assert.equal(attempts,1);
  assert(await page.evaluate(()=>location.search==="?standby=1"&&!sessionStorage.getItem("nexus.session")));
  await login(page).click();
  await live(page).waitFor();
  assert.equal(await page.getByText("平台管理员",{exact:true}).count(),0);
  assert.equal(await page.getByRole("button",{name:"租户与权限"}).count(),0);
  assert.equal(attempts,2);
  await page.unroute(bootstrap);
  console.log("PASS Docker callback 503, clean standby URL and manual sign-in");
  const viewer=await session(page,roots[1]);
  await page.route(viewer.api+"session",r=>r.fulfill({status:503}),{times:1});
  await logout(page).click();
  await retry.waitFor();
  await page.reload();
  await retry.waitFor();
  assert.equal(await login(page).count(),0);
  assert(await page.evaluate(()=>!sessionStorage.getItem("nexus.session")&&!!sessionStorage.getItem("nexus.revoking")));
  await page.evaluate(()=>window.dispatchEvent(new Event("online")));
  await login(page).waitFor();
  assert(await page.evaluate(()=>!sessionStorage.getItem("nexus.revoking")));
  await replay(viewer);
  assert(!(await ctx.cookies()).some(c=>c.name.startsWith("nexus_sid_")));
  await page.goto(roots[0]);
  await page.locator("#username").waitFor();
  assert.equal(loginCount,3);
  console.log("PASS switch accounts, Casdoor and Nexus outage, retry, credential prompt on fresh entry");

  // 模拟已在身份站点登录、控制台拒绝项目授权，此时仍能独立清除签发方身份。
  await page.route(roots[0]+"admin/v1/session?bootstrap=true",r=>r.fulfill({status:403}),{times:1});
  await signIn("nexus-viewer","viewer.password");
  await page.getByRole("button",{name:"切换账号"}).click();
  await login(page).click();
  await page.locator("#username").waitFor();
  assert.equal(await page.locator("#username").inputValue(),"");
  console.log("PASS denied callback, switch account and fresh sign-in");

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
    await mobile.goto(root+(root===roots[1]?"?standby=1":""));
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
} catch(e) {
  console.log(new URL(page.url()).origin, new URL(page.url()).pathname, e.name);
  console.log(e.stack?.split("\n").filter(line=>line.includes("casdoor-test.mjs")).join("\n"));
  process.exitCode = 1;
} finally { await closeBrowser(); }
