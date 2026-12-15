// 只连接 budget.py 拉起的临时控制面。通过界面组合权限、限制项目并编辑授权。
import { preview } from "vite";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const base = process.env.POLICY_BASE;
assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(![19100, 19101].includes(Number(new URL(base).port)));
const server = await preview({
  configFile: false,
  preview: {
    host: "127.0.0.1",
    port: 19261,
    strictPort: true,
    proxy: { "/admin/v1/": base },
  },
});
const browser = await chromium.launch({ channel: "chrome", headless: true });
try {
  const url = "http://127.0.0.1:19261/";
  const page = await browser.newPage();
  await page.goto(url);
  await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
  await page.locator("button[type=submit]").click();
  await page.getByText("租户与权限", { exact: true }).click();
  const panel = page.locator(".ant-drawer-body");
  const click = async (label) =>
    panel.getByText(label, { exact: true }).click();
  const pick = async (id, label) => {
    await panel.locator("#membership_" + id).press("Enter");
    await page
      .locator(".ant-select-dropdown:visible .ant-select-item-option-content")
      .getByText(label, { exact: true })
      .click();
  };
  await panel.locator("summary").filter({ hasText: "自定义角色" }).click();
  await panel.locator("#policy_role").fill("C_CHECK");
  await panel.locator("#policy_name").fill("监控专员");
  await panel.locator("#policy_hours").fill("2");
  await click("保存角色");
  await panel.getByText(/ROLE · C_CHECK/).waitFor();
  await panel.locator("#membership_login").fill("watcher");
  await pick("role", "监控专员");
  await pick("range", "仅指定项目");
  await panel.locator(".ant-select-selector:has(#membership_projects)").click();
  await page
    .locator(".ant-select-dropdown:visible .ant-select-item-option-content")
    .filter({hasText:/ #1$/})
    .click();
  await page.keyboard.press("Escape");
  await click("创建成员");
  const password = await panel.locator("code").innerText();
  await click("编辑授权");
  await panel.locator("#membership_starts").fill("2099-02-01T00:00:00");
  await panel.getByText(/等待生效/).waitFor();
  await click("保存授权");
  await panel.getByText(/ASSIGN_C_CHECK · watcher/).waitFor();
  const mobile = await browser.newPage({
    viewport: { width: 390, height: 900 },
  });
  await mobile.goto(url);
  await mobile.locator("input[autocomplete=username]").fill("watcher");
  await mobile.locator("input[type=password]").fill(password);
  await mobile.locator("button[type=submit]").click();
  await mobile.getByText("当前账号没有有效项目授权").waitFor();
  console.log(
    "Role creation, visual scope, time preview, edit and mobile denial OK",
  );
} finally {
  await browser.close();
  server.httpServer.close();
}
