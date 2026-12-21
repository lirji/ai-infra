import { localSessionCleanup } from "./local-session-cleanup.mjs";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch({ channel: "chrome", headless: true });
const closeBrowser=localSessionCleanup(browser);
const page = await browser.newPage({ viewport: { width: 1400, height: 980 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.setDefaultTimeout(15000);
const via = (label) => page.locator("nav a").filter({ hasText: label }).click();
const action = (name) => page.getByRole("button", { name }).click();
try {
  await page.goto("http://127.0.0.1:19104/");
  await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
  await page.locator("button[type=submit]").click();
  await via("流量管理");
  await page.getByText("mock-3", { exact: true }).waitFor();
  await page.getByText("OpenAI 每日预算", {exact:false}).first().waitFor();
  await action("编辑规则");
  await page.locator(".ant-modal .ant-select-selector").click();
  await page
    .locator(".ant-select-item-option")
    .filter({ hasText: "前缀亲和" })
    .click();
  await action("保存规则");
  await page.locator(".stats").getByText("前缀亲和").waitFor();
  await page
    .locator(".ant-message-notice")
    .first()
    .waitFor({ state: "hidden" });
  await page.screenshot({ path: "../.local/routing.png" });
  await action("编辑规则");
  await page.locator(".ant-modal .ant-select-selector").click();
  await page
    .locator(".ant-select-item-option")
    .filter({ hasText: "加权轮询" })
    .click();
  await action("保存规则");
  await page.locator(".stats").getByText("加权轮询").waitFor();
  await via("性能实验");
  await action("运行实验");
  await page.getByText("已完成本地模拟实验").waitFor();
  await page.getByText("延迟自适应", {exact:true}).waitFor();
  await page.locator(".ant-table-row-expand-icon").first().click();
  await page.locator(".ant-table-expanded-row").first().waitFor();
  await page
    .locator(".ant-message-notice")
    .first()
    .waitFor({ state: "hidden" });
  await page.screenshot({ path: "../.local/lab.png" });
  await via("算力中心");
  await page.getByText("docker-desktop", { exact: true }).waitFor();
  await page.setViewportSize({ width: 390, height: 860 });
  for (const section of ["算力中心", "流量管理", "性能实验"]) {
    await via(section);
    await page.locator("article section").first().waitFor();
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      390,
    );
    await page
      .locator(".ant-message-notice")
      .first()
      .waitFor({ state: "hidden" });
    await page.screenshot({ path: "../.local/" + section + ".png" });
  }
  assert.deepEqual(errors, []);
  console.log("Fleet, lab, inventory and mobile OK");
} finally {
  await closeBrowser();
}
