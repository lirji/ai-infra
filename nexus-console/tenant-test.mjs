// 手动真实验收。创建独立低预算租户，结束后停用并保留审计。
import { localSessionCleanup } from "./local-session-cleanup.mjs";
import { chromium } from "playwright";
import assert from "node:assert/strict";
import { setTimeout as wait } from "node:timers/promises";

assert.equal(process.env.NEXUS_TENANT_SMOKE, "1");
const code = "check-" + Date.now();
const login = "member-" + Date.now();
const root = "http://127.0.0.1:19100/admin/v1";
const admin = "admin:" + process.env.ADMIN_PASSWORD;
const tenant = "/tenancy/" + code;
async function api(path, body, user = admin, status = 200) {
  const res = await fetch(root + path, {
    method: body ? "POST" : "GET",
    headers: {
      "Content-Type": "application/json",
      "X-Nexus": "console",
      Authorization: "Basic " + Buffer.from(user).toString("base64"),
    },
    body: JSON.stringify(body),
  });
  assert.equal(res.status, status, path + " HTTP " + res.status);
  if (status === 200) return res.json();
}
const browser = await chromium.launch({ channel: "chrome", headless: true });
const closeBrowser=localSessionCleanup(browser);
let id, key;
async function synced() {
  for (let i = 0; i < 60; i++) {
    const { policy } = await api("/projects/1");
    const { nodes } = await api("/projects/1/platform");
    if (
      policy.ack === policy.version &&
      ["A", "B"].every((id) =>
        nodes.some(
          (n) => n.node === id && n.online && n.version >= policy.version,
        ),
      )
    )
      return;
    await wait(250);
  }
  throw Error("策略未同步");
}
async function signin(user, password, width) {
  const page = await browser.newPage({ viewport: { width, height: 920 } });
  page.setDefaultTimeout(12000);
  await page.goto("http://127.0.0.1:19104/");
  await page.locator("input[autocomplete=username]").fill(user);
  await page.locator("input[type=password]").fill(password);
  await page.locator("button[type=submit]").click();
  return page;
}
try {
  const page = await signin("admin", process.env.ADMIN_PASSWORD, 1360);
  await page.getByText("租户与权限", { exact: true }).click();
  const panel = page.locator(".ant-drawer-body");
  await panel.getByText("创建租户", { exact: true }).click();
  for (const [field, value] of Object.entries({
    code,
    title: code,
    project: "验证项目",
    budget: "0.10",
  }))
    await panel.locator("#provision_" + field).fill(value);
  await panel.getByText("开通租户", { exact: true }).click();
  await panel
    .getByText("TENANT_CREATE", { exact: false })
    .filter({ hasText: "验证项目" })
    .waitFor();
  id = (await api(tenant)).scope.id;
  await panel.locator("#membership_login").fill(login);
  await panel.locator("#membership_role").press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .getByText("项目运营", { exact: true })
    .click();
  await panel.getByText("创建成员", { exact: true }).click();
  const password = await panel.locator("code").innerText();
  const user = login + ":" + password;
  const mobile = await signin(login, password, 390);
  await mobile.getByText("项目运营", { exact: true }).waitFor();
  assert.equal(await mobile.getByText("租户与权限").count(), 0);
  assert.ok(
    await mobile.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  await api("/projects/1", undefined, user, 403);
  await api(tenant, undefined, user, 403);
  key = await api(
    "/projects/" + id + "/keys",
    { label: "租户验收", hours: 1 },
    user,
  );
  await synced();
  const headers = {
    Authorization: "Bearer " + key.secret,
    "Content-Type": "application/json",
    "X-Expected-Project": String(id),
  };
  const gateway = "http://127.0.0.1:19102/v1/";
  assert.equal(
    (
      await fetch(gateway + "models", {
        headers: { ...headers, "X-Expected-Project": "1" },
      })
    ).status,
    403,
  );
  const response = await fetch(gateway + "chat/completions", {
    method: "POST",
    headers,
    body: JSON.stringify({
      model: "nexus-chat",
      messages: [{ role: "user", content: "Only return OK" }],
      max_tokens: 32,
    }),
  });
  assert.equal(response.status, 200);
  assert.equal((await response.json()).choices[0].message.content.trim(), "OK");
  await api(tenant, {
    version: (await api(tenant)).scope.version,
    action: "REMOVE",
    login,
  });
  await synced();
  for (const port of [19102, 19109])
    assert.equal(
      (await fetch("http://127.0.0.1:" + port + "/v1/models", { headers }))
        .status,
      401,
    );
  await mobile.locator("input[type=password]").waitFor({ timeout: 20000 });
  console.log("Tenant browser, scoped OpenAI and revocation OK", id);
} finally {
  try {
    await closeBrowser();
  } finally {
    const result = await fetch(root + tenant, {
      headers: {
        Authorization: "Basic " + Buffer.from(admin).toString("base64"),
      },
    });
    if (result.ok) {
      const { scope } = await result.json();
      if (scope.enabled)
        await api(tenant, { version: scope.version, action: "SUSPEND" });
      await synced();
    } else assert.equal(result.status, 403);
  }
}
