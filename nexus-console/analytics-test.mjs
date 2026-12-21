// 仅查询真实管理数据。验证告警筛选、项目快照和重新加载后的会话。
import { localSessionCleanup } from "./local-session-cleanup.mjs";
import {chromium} from "playwright";
import assert from "node:assert/strict";
const native=process.argv.includes("native");
const browser=await chromium.launch({channel:"chrome",headless:true});
const closeBrowser=localSessionCleanup(browser);
try {
 const page=await browser.newPage({viewport:{width:1360,height:940}});
 const url=native?"http://127.0.0.1:19104":"http://127.0.0.1:19204";
 page.on("response",r=>{if(r.url().includes("/admin/"))console.log(new URL(r.url()).pathname,r.status())});page.on("pageerror",e=>console.log(e.message));
 await page.goto(url+"/?emergency=1#/health");
 await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
 await page.locator("button[type=submit]").click();
 const center=page.locator("section").filter({has:page.getByText("统一告警中心",{exact:false})}).last();
 await center.getByText("运行组件",{exact:true}).first().waitFor();
 const search=center.getByLabel("搜索告警");
 if(!native){
   await center.locator(".ant-segmented-item").filter({hasText:"运行组件"}).click();
   await search.fill("NexusJetStreamDegraded");
   await center.getByText("NexusJetStreamDegraded",{exact:true}).waitFor();
 }
 await search.fill("not-a-rule-999");
 await center.getByText("没有匹配的告警规则").waitFor();
 await search.clear();
 await page.setViewportSize({width:390,height:900});
 await page.waitForTimeout(500);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);
 console.log(url,"alerts searchable and mobile width OK");
 if(!process.argv.includes("alerts-only")){
   await page.goto(url+(native?"/#/cost":"/?standby=1#/cost"));
   await page.reload();
   await page.getByText("ClickHouse · 离线快照",{exact:true}).waitFor();
   await page.getByText("耗时 P95",{exact:true}).first().waitFor();
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);
   console.log(url,"cost snapshot after refresh OK");
 }
} finally {await closeBrowser();}
