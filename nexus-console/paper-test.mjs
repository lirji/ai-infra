import { localSessionCleanup } from "./local-session-cleanup.mjs";
import {chromium} from "playwright";
import assert from "node:assert/strict";
const browser=await chromium.launch({channel:"chrome",headless:true});
const closeBrowser=localSessionCleanup(browser);
try {
 for(const width of [390,1360]){
  const page=await browser.newPage({viewport:{width,height:900}});
  page.setDefaultTimeout(12000);
  await page.goto("http://127.0.0.1:19104/");
  await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
  await page.locator("button[type=submit]").click();
  await page.locator("nav a").filter({hasText:"成本分析"}).click();
  await page.getByText("向量缓存 · 独立计量").waitFor();
  await page.getByText("text-embedding-3-small",{exact:false}).waitFor();
  await page.locator("nav a").filter({hasText:"模型评测"}).click();
  await page.locator("article .ant-select-selector").click();
  await page.locator(".ant-select-item-option").filter({hasText:"infra-holdout-v1"}).first().click();
  await page.getByText("独立判断题",{exact:false}).waitFor();
  await page.locator(".ant-select-dropdown").first().waitFor({state:"hidden"});
  assert.equal(await page.locator("article strong").count(),2);
  assert.equal(await page.locator("tr.ant-table-row").count(),12);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
  console.log(width,await page.locator("article strong").allTextContents());
  await page.screenshot({path:"../.local/paper-"+width+".png",fullPage:true});
  await page.close();
 }
}finally{await closeBrowser()}
