// 通过界面发送公开固定短句，临时项目密钥仅存内存，结束后撤销。
import { localSessionCleanup } from "./local-session-cleanup.mjs";
import {chromium} from "playwright";
import assert from "node:assert/strict";
const root="http://127.0.0.1:19100/admin/v1/projects/1";
const headers={Authorization:"Basic "+Buffer.from("admin:"+process.env.ADMIN_PASSWORD).toString("base64"),"X-Nexus":"console","Content-Type":"application/json"};
async function api(path="",body){
  const r=await fetch(root+path,{method:body?"POST":"GET",headers,body:JSON.stringify(body)});
  assert.equal(r.status,200);
  return r.json();
}
const state=await api();
assert.ok(state.live && state.history[0].provider==="openai" && !state.history[0].baseline);
const browser=await chromium.launch({channel:"chrome",headless:true});
const closeBrowser=localSessionCleanup(browser);
let item;
try{
  item=await api("/keys",{label:"真实控制台回归",hours:1});
  for(let i=0;i<40 && (await api()).policy.ack<item.version;i++)await new Promise(r=>setTimeout(r,200));
  assert.ok((await api()).policy.ack>=item.version);
  for(const width of [1360,390]){
    const page=await browser.newPage({viewport:{width,height:930}});
    page.setDefaultTimeout(35000);
    const errors=[];
    page.on("pageerror",e=>errors.push(e.name));
    await page.goto("http://127.0.0.1:19104/?emergency=1");
    await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
    await page.locator("button[type=submit]").click();
    const via=async name=>page.locator("nav a").filter({hasText:name}).click();
    const fit=async()=>assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    await via("流量管理");
    await page.getByText("OpenAI 流量管理").waitFor();
    await page.getByText("编辑规则").click();
    await page.getByText("编辑流量规则").waitFor();
    assert.equal(await page.getByText("副本 1 权重").isVisible(),false);
    await page.locator(".ant-modal-close").click();
    await page.locator(".ant-modal").waitFor({state:"hidden"});
    await fit();
    await via("在线调试");
    await page.getByPlaceholder("项目密钥",{exact:false}).fill(item.secret);
    await page.getByText("多轮窗口").click();
    await page.locator("textarea:visible").fill("Only reply OK.");
    await page.getByRole("button",{name:"发送请求"}).click();
    await page.locator(".result").getByText("已完成").waitFor();
    assert.match(await page.locator(".result").innerText(),/OK/);
    await page.getByText("已保留 1 轮",{exact:false}).waitFor();
    if(width>900){
      await page.getByText(/双路对比与会话记忆/).click()
      await page.getByText("同时对比").click()
      await page.getByText(/两路均按实际策略/).waitFor()
      assert.equal(await page.locator(".pairs pre").filter({hasText:/gpt-4.1.*ms[\s\S]*OK/}).count(),2)
      await page.getByRole("button",{name:"压缩对话"}).click()
      await page.waitForFunction(()=>document.querySelector("details textarea")?.value.length>0)
      await page.getByText(/双路对比与会话记忆/).click()
    }
    await page.getByText("清空历史").click();
    await page.getByText("已保留 0 轮",{exact:false}).waitFor();
    await page.getByText("单次",{exact:true}).click();
    await page.getByText("SQL 整数结果",{exact:true}).click();
    await page.locator("textarea:visible").fill("SELECT COUNT(*) FROM (VALUES (1),(2),(3)) t(k)");
    await page.getByRole("button",{name:"发送请求"}).click();
    await page.locator(".result").getByText("整数格式通过",{exact:false}).waitFor();
    assert.equal((await page.locator(".result p").innerText()).trim(),"3");
    await page.getByText("批量",{exact:true}).click();
    await page.getByLabel("批量提示词").fill("中".repeat(683));
    await page.getByText(/第 1 条超过/).waitFor();
    await fit();
    await via("模型评测");
    await page.getByText(/仅显示 OpenAI/).waitFor();
    assert.equal(await page.getByText("运行模拟评测").count(),0);
    await fit();
    assert.deepEqual(errors,[]);
    console.log(width,"OpenAI streaming, SQL scalar, quota, batch validation and evaluation OK");
    await page.close();
  }
}finally{
  try{if(item)await api("/keys/"+item.id+"/revoke",{});}finally{await closeBrowser();}
}
