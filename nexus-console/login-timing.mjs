// 仅访问本机真实控制台，独立浏览器上下文逐次测量并撤销会话。
import { localSessionCleanup } from "./local-session-cleanup.mjs";
import {chromium} from "playwright";
import assert from "node:assert/strict";
const browser=await chromium.launch({channel:"chrome",headless:true});
const closeBrowser=localSessionCleanup(browser);
try{
  for(const port of [19104,19204]){
    const samples=[];
    for(let i=0;i<5;i++){
      const page=await browser.newPage();
      try{
        await page.goto("http://127.0.0.1:"+port+"/?emergency=1");
        await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
        const session=page.waitForResponse(r=>new URL(r.url()).pathname==="/admin/v1/session"&&r.request().method()==="POST");
        await page.locator("button[type=submit]").evaluate(button=>{
          performance.mark("login-start");
          button.click();
        });
        const response=await session;
        assert.equal(new URL(response.url()).port,String(port));
        assert.equal(response.status(),200);
        await page.locator('[data-area="live"]').waitFor({timeout:15000});
        const sample=await page.evaluate(()=>{
          const start=performance.getEntriesByName("login-start")[0].startTime;
          const requests=performance.getEntriesByType("resource").filter(r=>r.startTime>=start);
          const login=requests.find(r=>new URL(r.name).pathname==="/admin/v1/session");
          return {session:Math.round(login.responseEnd-start),home:Math.round(performance.now()-start),
            tenancy:requests.filter(r=>new URL(r.name).pathname==="/admin/v1/tenancy").length};
        });
        samples.push(sample);
        const revoked=page.waitForResponse(r=>r.request().method()==="DELETE"&&r.url().endsWith("/session"));
        await page.getByRole("button",{name:"退出登录"}).first().click();
        assert.equal((await revoked).status(),204);
      }finally{await page.close()}
    }
    const median=key=>samples.map(s=>s[key]).sort((a,b)=>a-b)[2];
    console.log(port,JSON.stringify(samples),"median ms",median("session"),median("home"));
  }
}finally{await closeBrowser()}
