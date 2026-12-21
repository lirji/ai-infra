// 使用真实页面和只读接口。模板与策略编辑只操作草稿，不改变用户项目。
import { localSessionCleanup } from "./local-session-cleanup.mjs";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch({ channel: "chrome", headless: true });
const closeBrowser=localSessionCleanup(browser);
try {
  for (const width of [390, 1360]) {
    const page = await browser.newPage({ viewport: { width, height: 920 } });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("response", (r) => {
      if (r.status() >= 400 && r.url().includes("/governance/"))
        errors.push(String(r.status()));
    });
    page.on("requestfailed", (r) => {
      if (r.url().includes("/admin/"))
        console.log(new URL(r.url()).pathname, r.failure()?.errorText);
    });
    page.setDefaultTimeout(26000);
    await page.goto("http://127.0.0.1:19104/");
    await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
    await page.locator("button[type=submit]").click();
    for (const path of [
      "topology",
      "catalog",
      "channels",
      "simulate",
      "templates",
      "queue",
      "planner",
      "datasets",
      "ranking",
      "finops",
      "security",
      "risks",
      "latency",
      "diagnosis",
      "drills",
      "developer",
    ]) {
      await page.locator('nav a[href="#/' + path + '"]').click();
      const panel = page.locator('[data-studio="/' + path + '"]');
      await panel.locator("section h2").first().waitFor();
      if (path === "templates") {
        await panel.getByLabel("版本正文").fill("你好 {{who}}");
        await panel.getByLabel("who", { exact: true }).fill("平台");
        assert.equal(await panel.locator("pre").innerText(), "你好 平台");
      }
      if (path === "datasets") {
        await panel
          .getByLabel("版本正文")
          .fill('[{"question":"q","expected":1,"split":"DEV"}]');
        await panel.getByPlaceholder("候选答案 JSON 数组").fill("[1]");
        await panel.getByText(/命中 1 题/).waitFor();
      }
      if (path === "planner") {
        await panel.getByLabel("张量并行 TP").fill("3");
        await panel.getByText(/整除/).waitFor();
      }
      if (path === "security") {
        await panel.getByRole("switch").first().click();
        await panel.getByText("保存网关策略").click();
        await page.getByText(/更新本项目策略/).waitFor();
        await page.keyboard.press("Escape");
      }
      if (path === "drills") {
        await panel.locator(".ant-select-selector").first().click();
        await page.locator(".ant-select-item-option").first().click();
        await panel.getByText("运行预演").click();
        await panel.getByText("导出预演记录").waitFor();
      }
      await page.evaluate(() => document.fonts.ready);
      assert.equal(
        await page.evaluate(() => document.documentElement.scrollWidth),
        width,
        path,
      );
      console.log(width, path);
    }
    assert.deepEqual(errors, []);
    await page.close();
  }
} finally {
  await closeBrowser();
}
