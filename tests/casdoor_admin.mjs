// 仅在本机双控制面运行。--write 在受控租户创建和删除一个无成员的随机角色。
import { localSessionCleanup } from "../nexus-console/local-session-cleanup.mjs";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { randomBytes } from "node:crypto";
import assert from "node:assert/strict";

const { chromium } = createRequire(new URL("../nexus-console/package.json", import.meta.url))("playwright");
const password = readFileSync(new URL("../.local/nexus-sso/platform.password", import.meta.url), "utf8").trim();
const permissions = ["BILLING", "KEYS", "MEMBERS", "MONITOR", "RELEASE", "SYSTEM", "TENANT", "WORKSPACE"];
const browser = await chromium.launch({channel:"chrome", headless:true});
const closeBrowser=localSessionCleanup(browser);
const ctx = await browser.newContext({locale:"en-US"});
const page = await ctx.newPage();
page.setDefaultTimeout(18000);

async function checkWrite(api, headers) {
  const url = api+"tenancy/nexus-sso";
  const role = "C_TEST_"+randomBytes(8).toString("hex").toUpperCase();
  const read = async () => {
    const result = await ctx.request.get(url,{headers});
    assert.equal(result.status(),200);
    return result.json();
  };
  const change = async (version, data) => {
    const result = await ctx.request.post(url,{headers,data:{version,role,...data}});
    assert.equal(result.status(),200);
  };
  const before = await read();
  assert(before.centralMonitor && !before.roles.some(r=>r.code===role));
  await change(before.scope.version,{action:"ROLE",name:"管理员写入验证",actions:["MONITOR"],hours:1});
  const after = await read();
  assert(after.roles.some(r=>r.code===role));
  await change(after.scope.version,{action:"DELETE_ROLE"});
  assert(!(await read()).roles.some(r=>r.code===role));
  console.log("PASS role creation, readback and deletion");
}

try {
  for (const port of [19104,19204]) {
    const root = "http://127.0.0.1:"+port+"/";
    const api = root+"admin/v1/";
    // Docker 普通书签会回到主站。显式进入第二端并确认签发会话的实际来源。
    const created = page.waitForResponse(r=>r.request().method()==="POST" &&
      new URL(r.url()).pathname==="/admin/v1/session");
    await page.goto(root+(port===19204?"?standby=1":""));
    if (port === 19104) {
      await page.locator("#username").waitFor();
      assert.equal(new URL(page.url()).origin,"http://127.0.0.1:18190");
      await page.locator("#username").fill("nexus-admin");
      await page.locator("#password").fill(password);
      await page.getByRole("button",{name:"Sign In",exact:true}).click();
    }
    const session=await created;
    assert.equal(new URL(session.url()).origin+"/",root);
    assert.equal(session.status(),200);
    await page.getByText("平台管理员",{exact:true}).first().waitFor();
    assert.equal(new URL(page.url()).origin+"/",root);
    await page.reload();
    await page.getByText("平台管理员",{exact:true}).first().waitFor();
    assert.equal(new URL(page.url()).origin+"/",root);
    await page.getByRole("button",{name:"个人中心"}).click();
    const drawer=page.getByRole("dialog",{name:"个人中心"});
    await drawer.getByRole("tab",{name:"全站审计"}).click();
    await drawer.getByText("登录成功").first().waitFor();
    await page.keyboard.press("Escape");
    await drawer.waitFor({state:"hidden"});
    await page.getByRole("button",{name:"租户与权限"}).click();
    await page.getByText("新增项目",{exact:true}).waitFor();
    const sid = await page.evaluate(()=>sessionStorage.getItem("nexus.session"));
    assert(/^[a-f0-9]{48}$/.test(sid));
    const paired=(await ctx.cookies(api+"tenancy")).find(c=>c.name==="nexus_sid_"+sid);
    assert(paired?.httpOnly);
    const headers = {Authorization:"Nexus "+sid,"X-Nexus":"console"};
    const identity = await (await ctx.request.get(api+"tenancy",{headers})).json();
    assert(identity.platform && /^@[a-f0-9-]{36}$/.test(identity.login));
    const active = identity.projects.filter(p=>p.enabled);
    for (const tenant of ["alpha","beta","nexus-sso"]) assert(active.some(p=>p.tenant===tenant));
    for (const p of active) {
      assert.equal(p.role,"PLATFORM");
      assert.deepEqual(p.permissions,permissions);
      assert.equal((await ctx.request.get(api+"projects/"+p.id+"/overview",{headers})).status(),200);
    }
    console.log(port,"PASS platform administrator",active.map(p=>p.id),permissions);
    if (process.argv.includes("--write")) await checkWrite(api,headers);
    assert.equal((await ctx.request.delete(api+"session",{headers})).status(),204);
    const replay=await fetch(api+"tenancy",{headers:{...headers,Cookie:paired.name+"="+paired.value},redirect:"error"});
    assert.equal(replay.status,401);
    console.log(port,"PASS old admin session denied");
  }
} finally {
  await closeBrowser();
}
