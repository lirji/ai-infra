// 只连接临时控制面。预览服务不转发推理请求。
import { preview } from "vite";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const base = process.env.EVOLUTION_CONTROL;
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(base));
const server = await preview({
  configFile: false,
  build: { outDir: "../.local/evo-dist" },
  preview: { port: 0, host: "127.0.0.1", proxy: { "/admin/v1/": base } },
});
const browser = await chromium.launch({ channel: "chrome", headless: true });
try {
  for (const width of [1360, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 925 } });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("response", (r) => {
      if (r.status() >= 400 && r.url().includes("/governance/"))
        errors.push(new URL(r.url()).pathname);
    });
    page.setDefaultTimeout(15000);
    await page.goto(
      "http://127.0.0.1:" + server.httpServer.address().port + "/#/profiles",
    );
    await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
    await page.locator("button[type=submit]").click();
    for (const key of [
      "profiles",
      "tickets",
      "trace",
      "events",
      "changes",
      "expiry",
      "quality",
      "forecast",
      "savings",
      "reliability",
      "tco",
      "compare",
      "sdk",
    ]) {
      await page.locator('nav a[href="#/' + key + '"]').click();
      const panel = page.locator('[data-evolution="/' + key + '"]');
      await panel.locator("section h2").first().waitFor();
      if (key === "profiles") {
        await panel.getByText("gpt-4.1-mini", { exact: true }).waitFor();
        await panel.screenshot({
          path: "../.local/evolution-" + width + ".png",
        });
        await panel.getByRole("button", { name: "编辑限制" }).first().click();
        await page
          .getByLabel("上下文上限（含预留输出）")
          .fill(String(width + 100));
        await page.getByText("保存限制").click();
        await page.locator(".ant-popconfirm .ant-btn-primary").click();
        await panel.getByText(String(width + 100), { exact: true }).waitFor();
      }
      if (key === "tickets") {
        await panel.getByRole("link", { name: "链路" }).first().click();
        await page.waitForURL(/trace\?id=/);
        await page.goBack();
        await panel.locator("section h2").waitFor();
      }
      if (key === "tco") {
        const inputs = panel.locator("input");
        for (const [i, n] of ["2", "100", "20", "3"].entries())
          await inputs.nth(i).fill(n);
        await panel.getByText("-140.00", { exact: true }).waitFor();
      }
      if (key === "compare") await panel.locator("mark").first().waitFor();
      if (key === "sdk") {
        const download = page.waitForEvent("download");
        await panel.getByText("下载 Python 模块").click();
        assert.equal((await download).suggestedFilename(), "nexus_client.py");
      }
      assert.equal(
        await page.evaluate(() => document.documentElement.scrollWidth),
        width,
        key,
      );
      console.log(width, key);
    }
    assert.deepEqual(errors, []);
    await page.close();
  }
} finally {
  await browser.close();
  await server.close();
}
