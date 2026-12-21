// 真实控制台只读回归。检查跨页请求定位、题库分页、移动端溢出与表单初始状态。
import { localSessionCleanup } from "./local-session-cleanup.mjs";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch({ channel: "chrome", headless: true });
const closeBrowser=localSessionCleanup(browser);
try {
  for (const width of [1360, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 930 } });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.name));
    page.setDefaultTimeout(9000);
    await page.goto("http://127.0.0.1:19104/?emergency=1");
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
    await page.getByText("回归题库与质量门禁").waitFor()
    const save=page.getByRole("button",{name:"保存题目"})
    assert(await save.isDisabled())
    await page.getByPlaceholder("公开问题").fill("仅检查草稿")
    await page.getByPlaceholder("参考答案（JSON）").fill("42")
    assert(await save.isEnabled())
    const jobs=page.locator(".operations summary").filter({hasText:/^#/})
    if(await jobs.count())await jobs.first().click()
    const ballot = page.getByText("独立人工复核", { exact: true });
    if (await ballot.count()) {
      await page.getByPlaceholder("填写终评依据").fill("仅检查草稿");
      await page.getByText("暂时跳过", { exact: true }).click();
      assert.equal(
        await page.getByPlaceholder("填写终评依据").inputValue(),
        "",
      );
    }
    await page.getByText("查看题型明细与题库指纹", { exact: true }).click();
    await visit("语义缓存","live")
    const slider=page.locator(".operations input[type=range]").first()
    await slider.press("ArrowRight")
    assert.equal(await slider.inputValue(),"0.901")
    await visit("路由决策", "quality");
    const range = page.locator(".operations input[type=range]");
    await range.press("ArrowRight");
    assert.equal(await range.inputValue(), "3");
    await visit("提示词版本", "quality");
    await visit("费用对账", "billing");
    await page.locator(".operations .ant-select-selector").click();
    await page
      .locator(".ant-select-item-option")
      .filter({ hasText: "月报" })
      .click();
    await page
      .locator(".periods button")
      .filter({ hasText: "查看明细" })
      .first()
      .click();
    const dialog = page.getByRole("dialog");
    await dialog.getByText(/月报明细/).waitFor();
    await dialog.locator(".ant-table-row").first().waitFor();
    await dialog.locator(".ant-select-selector").click();
    const filtered = page.waitForResponse((r) =>
      r.url().includes("filter=EXCEPTION"),
    );
    await page
      .locator(".ant-select-item-option")
      .filter({ hasText: "仅异常" })
      .click();
    assert.equal((await filtered).status(), 200);
    await dialog
      .locator(".ant-table-row,.ant-table-placeholder")
      .first()
      .waitFor();
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await visit("告警处置", "incidents");
    await page.getByText("慢请求与失败定位").waitFor();
    const replay=page.getByRole("button",{name:"回放链路"}).first();
    if(await replay.count()){
      await replay.click();
      await page.getByText("定位用量记录").waitFor();
      await dialog.locator(".ant-modal-close").click();
      await dialog.waitFor({state:"hidden"});
    }
    await visit("组织与审计", "access");
    await page
      .locator(".operations button")
      .filter({ hasText: /分\s*配/ })
      .first()
      .click();
    await page.getByPlaceholder("负责人").fill("仅检查");
    await page.keyboard.press("Escape");
    await page.locator("nav a").filter({ hasText: "在线调试" }).click();
    await page.getByText("多轮窗口",{exact:true}).click()
    await page.getByText("超限自动摘要",{exact:true}).click()
    await page.getByText("服务端摘要历史与长期偏好").click()
    assert(await page.getByText("读取会话",{exact:true}).isDisabled())
    await page.getByText("多轮窗口",{exact:true}).click()
    await page.getByText(/双路对比与会话记忆/).click();
    assert(await page.getByText("同时对比").isDisabled());
    assert.deepEqual(errors, []);
    await page.close();
  }
} finally {
  await closeBrowser();
}
