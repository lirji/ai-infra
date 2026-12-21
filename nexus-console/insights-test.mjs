import { localSessionCleanup } from "./local-session-cleanup.mjs";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch({ channel: "chrome", headless: true });
const closeBrowser=localSessionCleanup(browser);
const page = await browser.newPage({viewport:{width:1360,height:960}});
page.setDefaultTimeout(12000);
const errors=[];
page.on("pageerror", err=>errors.push(err.message));
const via=label=>page.locator("nav a").filter({hasText:label}).click();
const text=t=>page.getByText(t,{exact:false}).first().waitFor();
try{
  await page.goto("http://127.0.0.1:19104/");
  await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
  await page.locator("button[type=submit]").click();
  for(const width of [1360,390]){
    await page.setViewportSize({width,height:900});
    for(const [tab,name,ready] of [["服务目标","health","请求成功率"],["成本分析","cost","按日期与模型核对"],["模型评测","eval","评测任务"]]){
      await via(tab);
      await text(ready);
      if(name==="cost"){
        await page.getByText("30 天",{exact:true}).click();
        await text(ready);
      }
      if(name==="eval" && width===1360){
        await page.getByRole("button",{name:"运行模拟评测"}).click();
        await text("1 / 3 通过");
        await text("3 / 3 通过");
      }
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width,tab);
      await page.screenshot({path:"../.local/"+name+"-"+width+".png",fullPage:true});
    }
  }
  assert.deepEqual(errors,[]);
  console.log("Insights: cost period, local evaluation, service targets and layout OK");
} finally {await closeBrowser()}
