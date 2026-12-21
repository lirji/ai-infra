import { localSessionCleanup } from "./local-session-cleanup.mjs";
import assert from "node:assert/strict";
import {chromium} from "playwright";
// 登录走真实入口。只在本浏览器延迟请求和注入故障，不改变工作区权限。
const base=process.argv[2]==="native"?"http://127.0.0.1:19104":"http://127.0.0.1:19204";
const browser=await chromium.launch({channel:"chrome",headless:true});
const closeBrowser=localSessionCleanup(browser);
try {
  const page=await browser.newPage();
  const identity="**/admin/v1/tenancy", pulse="**/admin/v1/projects/*/pulse";
  let checked=0,issued=0;
  page.on("request",r=>{if(r.url().endsWith("/session?bootstrap=true"))issued++});
  await page.route(identity,r=>{checked++;return r.continue()});
  await page.route(pulse,r=>r.fulfill({status:403}));
  await page.goto(base+"/?emergency=1");
  await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
  await page.locator("button[type=submit]").click();
  await page.getByText("当前登录或项目授权已失效").waitFor({timeout:15000});
  assert.equal(issued,1);
  assert.equal(checked,0);
  assert.equal(await page.locator(".ant-spin-spinning").count(),0);
  await page.unroute(pulse);
  await page.unroute(identity);
  await page.route(identity,async r=>{
    await new Promise(resolve=>setTimeout(resolve,3300));
    await r.continue();
  },{times:1});
  await page.reload();
  await page.getByRole("button",{name:"重新加载"}).waitFor({timeout:6000});
  await page.locator('[data-area="live"]').waitFor();
  await page.route("**/admin/v1/projects/*?page=0",r=>r.fulfill({status:503}),{times:1});
  await page.reload();
  await page.getByText("工作区数据暂时无法加载").waitFor();
  await page.getByRole("button",{name:/重\s*试/}).click();
  await page.locator('[data-area="live"]').waitFor();
  await page.getByRole("button",{name:"退出登录"}).first().click();
  await page.locator('input[type=password]').or(page.getByText("使用 Casdoor 登录",{exact:true})).waitFor();
  console.log(base,"PASS one login request, denied pulse, slow refresh, workspace retry");
} finally {await closeBrowser()}
