// 真实控制台只读回归。检查跨页请求定位、题库分页、移动端溢出与表单初始状态。
import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch({ channel: "chrome", headless: true });
try {
  for (const width of [1360, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 930 } });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.name));
    page.setDefaultTimeout(9000);
    await page.goto("http://127.0.0.1:19104/");
    await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
    await page.locator("button[type=submit]").click();
    async function visit(name, area) {
      await page.locator("nav a").filter({ hasText: name }).click();
      await page.locator('[data-area="' + area + '"]').waitFor();
      await page.evaluate(() => document.fonts.ready);
      assert.equal(
        await page.evaluate(() => document.documentElement.scrollWidth),
        width,
        name,
      );
      console.log(width, name);
    }
    await visit("运行概览", "live");
    await page.locator(".pulse button").nth(2).click();
    assert.equal(await page.locator(".minute button").count(), 60);
    assert(
      await page
        .locator(".minute i")
        .evaluateAll((nodes) => nodes.every((n) => n.offsetHeight >= 2)),
    );
    await page.screenshot({ path: "../.local/overview-" + width + ".png" });
    await visit("网关集群", "live");
    await visit("基准评测", "quality");
    await page.locator(".operations summary").click();
    await visit("路由决策", "quality");
    const range = page.locator(".operations input[type=range]");
    await range.press("ArrowRight");
    assert.equal(await range.inputValue(), "3");
    await visit("提示词版本", "quality");
    await visit("费用对账", "billing");
    await visit("告警处置", "incidents");
    await visit("组织与审计", "access");
    await page
      .locator(".operations button")
      .filter({ hasText: /分\s*配/ })
      .first()
      .click();
    await page.getByPlaceholder("负责人").fill("仅检查");
    await page.keyboard.press("Escape");
    await page.locator("nav a").filter({ hasText: "在线调试" }).click();
    await page.getByText(/双路对比与会话记忆/).click();
    assert(await page.getByText("同时对比").isDisabled());
    assert.deepEqual(errors, []);
    await page.close();
  }
} finally {
  await browser.close();
}
