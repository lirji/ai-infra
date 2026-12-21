import { localSessionCleanup } from "./local-session-cleanup.mjs";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch({ channel: "chrome", headless: true });
const closeBrowser=localSessionCleanup(browser);
const page = await browser.newPage({ viewport: { width: 1360, height: 960 } });
page.setDefaultTimeout(10000);
const errors = [];
page.on("pageerror", (e) => errors.push(e.name));
const button = (name) => page.getByRole("button", { name });
const via = (label) => page.locator("nav a").filter({ hasText: label }).click();
const confirm = async () => {
  const ok = page.locator(".ant-popconfirm .ant-btn-primary:visible");
  await ok.click();
  await ok.waitFor({ state: "hidden" });
};
const name = "mock-ui-" + Date.now();
try {
  await page.goto("http://127.0.0.1:19104/");
  await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
  await page.locator("button[type=submit]").click();
  await page.getByText("推理路径", { exact: false }).first().waitFor();
  await via("模型发布");
  await button("登记模型").click();
  await page.getByPlaceholder("mock-demo").fill(name);
  await page.locator(".ant-modal button[type=submit]").click();
  const row = (label) =>
    page.locator("section").first().locator("tr").filter({ hasText: label });
  await row(name).waitFor();
  await button("灰度发布").click();
  await page.locator(".ant-modal").getByText(name, {exact:true}).waitFor();
  await button("开始灰度").click();
  await page.getByText(name+" · 灰度 10%",{exact:true}).waitFor();
  await button("回退到稳定版").click();
  await confirm();
  await button("灰度发布").waitFor();
  await row(name).getByRole("button").click();
  await confirm();
  await row(name).getByText("当前版本").waitFor();
  // 新登记的模型排在最前，重复回归后原模型可能在后续页。
  const next = page.locator("section").first().locator(".ant-pagination-next:not(.ant-pagination-disabled)");
  while (!(await row("mock-chat").count()) && await next.count()) {
    const first = page.locator("section").first().locator("tbody tr[data-row-key]").first();
    const previous = await first.getAttribute("data-row-key");
    await next.click();
    await page.locator("section").first().locator('tr[data-row-key="' + previous + '"]').waitFor({ state: "detached" });
  }
  await row("mock-chat").getByRole("button").click();
  await confirm();
  await row("mock-chat").getByText("当前版本").waitFor();
  await via("访问密钥");
  await button("创建密钥").click();
  await page.locator(".ant-modal input#label").fill(name);
  await page.locator(".ant-modal button[type=submit]").click();
  const secret = (
    await page.locator(".ant-modal .ant-typography").first().innerText()
  ).trim();
  assert.ok(secret.startsWith("nx_"));
  await button("已保存").click();
  await via("在线调试");
  await page.getByPlaceholder("项目密钥", { exact: false }).fill(secret);
  await button("发送请求").click();
  await page.locator(".result").getByText("已完成").waitFor();
  await page.locator("textarea").fill("!slow");
  await button("发送请求").click();
  await page.locator(".result p").getByText("片段", { exact: false }).waitFor();
  await button("停止生成").click();
  await page.locator(".result").getByText("已取消").waitFor();
  await page.getByText("单次",{exact:true}).click();
  await page.getByText("语义缓存",{exact:true}).click();
  await page.getByText("智能路由",{exact:true}).click();
  await page.locator("textarea").fill("什么是语义缓存？");
  await button("发送请求").click();
  await page.locator(".result").getByText("缓存未命中").waitFor();
  await page.locator("textarea").fill("语义缓存是什么");
  await button("发送请求").click();
  await page.locator(".result").getByText("缓存命中").waitFor();
  await page.getByText("批量",{exact:true}).click();
  await button("提交批次").click();
  await page.getByText("批次已结束").waitFor();
  assert.equal(await page.locator("section small").filter({hasText:"缓存命中"}).count(),2);
  const batchID=(await page.locator("section .ant-typography").filter({hasText:/[0-9a-f]{64}/}).first().innerText()).match(/[0-9a-f]{64}/)[0];
  await page.getByText("单次",{exact:true}).click();
  await page.getByText("批量",{exact:true}).click();
  await button("最近批次").click();
  await page.getByText("进度 2/2 · 成功 2").waitFor();
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);
  await button("查看 "+batchID.slice(0,8)).click();
  await page.getByText("批次已结束").waitFor();
  assert.equal(await page.getByPlaceholder("输入批次编号恢复查询").inputValue(),batchID);
  await page.getByLabel("批量提示词").fill("中".repeat(683));
  await page.getByText("第 1 条超过").waitFor();
  assert.ok(await button("提交批次").isDisabled());
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);
  await page.setViewportSize({width:1360,height:960});
  await via("访问密钥");
  await row(name).getByRole("button").click();
  await confirm();
  await row(name).getByText("已撤销").waitFor();
  await via("运行概览");
  await page.reload();
  await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
  await page.locator("button[type=submit]").click();
  await page.locator("header .ant-select").click();
  await page
    .locator(".ant-select-item-option")
    .filter({ hasText: "验证工作区" })
    .click();
  await page.locator("header").getByText("验证工作区").waitFor();
  await page.locator("tr.ant-table-row").first().waitFor();
  await page.screenshot({ path: "../.local/desktop.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../.local/mobile.png" });
  assert.equal(
    await page.evaluate(() => document.documentElement.scrollWidth),
    390,
  );
  await via("请求记录");
  await page.getByText("OpenAI 用量与费用").waitFor();
  assert.equal(await page.locator(".cost strong").count(), 4);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  await page.locator("button.ant-table-row-expand-icon").first().click();
  await page.locator(".ant-table-expanded-row").first().waitFor();
  const chain = await page.locator(".trace-detail .ant-typography").nth(1).innerText();
  const trace = chain.match(/[a-f0-9]{32}/)?.[0];
  assert.ok(trace);
  await page.getByPlaceholder("请求编号或链路编号").fill(trace);
  await page.getByPlaceholder("请求编号或链路编号").press("Enter");
  await page.getByText("匹配 1 条").waitFor();
  assert.equal(await page.locator("tbody tr[data-row-key]").count(), 1);
  await button("退出登录").click();
  await page.locator("input[type=password]").waitFor();
  assert.deepEqual(errors, []);
  console.log("T11 browser OK");
} finally {
  await closeBrowser();
}
