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
    async function via(name, match) {
      console.log(width, name);
      await page.locator("nav a").filter({ hasText: name }).click();
      await page.locator(".platform").getByText(match).first().waitFor();
      assert.equal(
        await page.evaluate(() => document.documentElement.scrollWidth),
        width,
        name,
      );
    }
    await via("网关集群", "已同步");
    await via("基准评测", "Java int");
    await page.locator(".platform .ant-pagination-item-2").click();
    await page.getByText("查看路由错题").click();
    await page.locator(".platform details summary").first().click();
    await page.getByText("收起错题").click();
    await page.getByText("首次独立测试").click();
    await page.getByText("调整后同题复测").last().click();
    const review = page.locator(".review").filter({ hasText: "开放题盲评" });
    await review.getByText("开始盲评").click();
    await review.getByText("1 部分正确").click();
    await review.getByText("下一份").click();
    await review.getByText(/第 2 .*已评 1 份/).waitFor();
    const file = page.waitForEvent("download");
    await review.getByText("导出评分").click();
    const download = await file;
    const chunks = [];
    for await (const chunk of await download.createReadStream())
      chunks.push(chunk);
    assert.equal(
      JSON.parse(Buffer.concat(chunks)).report.filter((x) => x.score === 1)
        .length,
      1,
    );
    assert.ok(
      JSON.parse(Buffer.concat(chunks)).report.every(
        (x) => !("model" in x) && !("sample" in x),
      ),
    );
    await download.delete();
    await review.getByText("收起盲评").click();
    await page.locator("nav a").filter({ hasText: "在线调试" }).click();
    await page.getByText("多轮窗口").click();
    await page.getByText("清空历史").click();
    await page.getByText("已保留 0 轮", { exact: false }).waitFor();
    await via("预算治理", "密钥日限额");
    await via("提示词版本", "最近 30 个版本");
    await page.locator(".platform textarea").fill("本地草稿");
    await via("语义缓存", "向量阈值");
    await via("路由决策", "请求详情");
    await page.getByText(/8 类配对及计费完整/).waitFor();
    await page.locator(".platform").getByText("请求详情").first().click();
    await page.getByText("匹配 1 条").waitFor();
    assert.deepEqual(errors, []);
    console.log(
      width,
      "platform navigation, dataset, controls, request drilldown OK",
    );
    await page.close();
  }
} finally {
  await closeBrowser();
}
