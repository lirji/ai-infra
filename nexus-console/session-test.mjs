// 真实管理入口登录，验证刷新、短暂故障、跨标签隔离和服务端撤销。
import { localSessionCleanup } from "./local-session-cleanup.mjs";
import assert from "node:assert/strict";
import {chromium} from "playwright";
const base=process.argv[2]==="native"?"http://127.0.0.1:19104":"http://127.0.0.1:19204";
const browser=await chromium.launch({channel:"chrome",headless:true});
const closeBrowser=localSessionCleanup(browser);
try {
  const context=await browser.newContext();
  const page=await context.newPage();
  const password=page.locator('input[type=password]');
  const live=page.getByRole("button",{name:"退出登录"}).first();
  const login=async()=>{
    await password.fill(process.env.ADMIN_PASSWORD);
    await page.locator('button[type=submit]').click();
    await live.waitFor();
  };
  await page.goto(base+"/?emergency=1");
  await login();
  const cookies=await context.cookies(base+"/admin/v1/tenancy");
  const session=cookies.find(c=>c.name.startsWith("nexus_sid_"));
  assert(session?.httpOnly && session.sameSite==="Strict");
  await page.locator('nav a[href="#/health"]').click();
  await page.getByText("故障排查",{exact:true}).waitFor();
  const stored=await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]));
  assert(!stored.includes("Basic ")&&!stored.includes(session.value)&&!stored.includes(process.env.ADMIN_PASSWORD));
  const other=await context.newPage();
  await other.goto(base+"/?emergency=1");
  await other.locator('input[type=password]').waitFor();
  await other.close();
  await page.route("**/admin/v1/tenancy",r=>r.fulfill({status:503}),{times:1});
  await page.reload();
  await page.getByText("故障排查",{exact:true}).waitFor();
  assert.equal(new URL(page.url()).hash,"#/health");
  console.log("refresh OK, retry OK, isolated tab OK",base);
  const response=page.waitForResponse(r=>r.url().endsWith("/admin/v1/session")&&r.request().method()==="DELETE");
  await page.getByRole("button",{name:"退出登录"}).first().click();
  assert.equal((await response).status(),204);
  await page.reload();
  await page.locator('input[type=password]').or(page.getByText("使用 Casdoor 登录",{exact:true})).waitFor();
  const old=await context.request.get(base+"/admin/v1/tenancy",{headers:{
    Cookie:session.name+"="+session.value,Authorization:"Nexus "+session.name.slice("nexus_sid_".length)}});
  assert.equal(old.status(),401);
  await page.goto(base+"/?emergency=1");
  await login();
  await context.clearCookies();
  await page.reload();
  await page.locator('input[type=password]').or(page.getByText("使用 Casdoor 登录",{exact:true})).waitFor();
  assert(!await live.count());
  console.log("logout, revoked session and missing cookie OK");
} finally {await closeBrowser();}
