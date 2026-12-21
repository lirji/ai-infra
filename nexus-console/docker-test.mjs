// 仅访问本机 Docker 实例。除登录和撤销本轮会话外，不做业务写入或模型调用。
import { localSessionCleanup } from "./local-session-cleanup.mjs";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch({ channel: "chrome", headless: true });
const closeBrowser=localSessionCleanup(browser);
try {
  for (const width of [1360, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 940 } });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("response", (r) => {
      if (r.status() >= 400 && r.url().includes("/admin/v1/projects/"))
        errors.push([r.status(), new URL(r.url()).pathname]);
    });
    page.setDefaultTimeout(20000);
    await page.goto("http://127.0.0.1:19204/?emergency=1");
    await page.locator("input[type=password]").fill(process.env.ADMIN_PASSWORD);
    await page.locator("button[type=submit]").click();
    await page.locator('[data-area="live"]').waitFor();
    for (const key of [
      "profiles",
      "cockpit",
      "recovery","monthly","lab-routing",
      "patrol", "capacity", "releases", "settings",
      "topology",
      "diagnosis",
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
      "developer",
      "health",
    ]) {
      await page.locator('nav a[href="#/' + key + '"]').click();
      if (key === "health") {
        const ops = page.getByRole("link", {name: /统一运维看板/});
        await ops.waitFor();
        assert.equal(await ops.getAttribute("href"), "http://127.0.0.1:19206/d/nexus-ops");
        assert.equal(await ops.getAttribute("target"), "_blank");
      }
      if (key === "profiles" && width === 1360) {
        const full = [];
        const observe = r => { if (/projects\/1(\?|$)/.test(r.url())) full.push(r.url()); };
        page.on("request",observe);
        const pulse = await page.waitForResponse(r => r.url().endsWith("/1/pulse") && r.ok());
        if (!(await pulse.json()).billingActive) await page.getByText(/当前为备用副本/).waitFor();
        page.off("request", observe);
        assert.equal(full.length,0);
      }
      if (key === "health") {
        for (const port of ["19205", "19206", "19215"])
          await page
            .locator('a[href^="http://127.0.0.1:' + port + '/"]')
            .first()
            .waitFor();
      } else {
        const panel = page.locator(
          ["recovery","monthly","lab-routing","patrol","capacity","releases","settings","developer","cockpit","topology","diagnosis"].includes(key)
            ? `[data-studio="/${key}"]`
            : '[data-evolution="/' + key + '"]',
        );
        await panel.locator("section h2").first().waitFor();
        if (["cockpit","topology","diagnosis"].includes(key)) {
          const live = panel.getByRole("region", { name: "实时性能诊断" });
          await live.locator(".runtime-nodes").getByText("网关 A", {exact:true}).waitFor();
          assert.equal(await live.locator(".runtime-nodes meter").count(),4);
          const update = page.waitForResponse(r=>r.url().endsWith("/runtime-health") && r.ok());
          await live.getByRole("button",{name:"刷新采样"}).click();
          await update;
        }
        if(key==="patrol"){
          assert.equal(await panel.locator(".patrol-strip i").count(),240);
          const download=page.waitForEvent("download");
          await panel.getByText("导出巡检复盘").click();
          const file=await download;
          assert.equal(file.suggestedFilename(),"patrol.json");
          await file.delete();
        }
        if(key==="capacity"){
          const range=panel.getByLabel("容量预计增长");
          await range.press("ArrowRight");
          assert.equal(await range.inputValue(),"30");
        }
        if(key==="releases"){
          const select=panel.getByLabel("对照发布版本");
          if(await select.count() && await select.locator("option").count()>1) {
            const next=await select.selectOption({index:1});
            await panel.getByText("对照 v"+next[0]+" ·",{exact:false}).waitFor();
          }
        }
        if(key==="recovery"){
          const sequence=panel.getByLabel("演练结果序列");
          await sequence.fill("1".repeat(20));
          await panel.getByText(/达到回退条件/).waitFor();
          await sequence.fill("0".repeat(20));
          await panel.getByText(/保持当前灰度/).waitFor();
          assert(await panel.getByText("发起审批").isDisabled());
        }
        if(key==="monthly"){
          const selector=panel.getByLabel("费用分组");
          for(const value of ["key","client","owner","model"])await selector.selectOption(value);
          const download=page.waitForEvent("download");
          await panel.getByText("导出月报").click();
          const report=await download;
          assert(report.suggestedFilename().startsWith("operations-"));
          await report.delete();
          await panel.getByLabel("报表月份").selectOption({index:1});
          await panel.getByText("自动对账 · 生成与嵌入").waitFor();
        }
        if(key==="lab-routing"){
          await panel.getByLabel("模拟质量差").press("ArrowRight");
          await panel.getByText(/允许质量差 3/).waitFor();
          await panel.getByLabel("本地检查提示词").fill("示例\n示例");
          await panel.getByText(/重复行约 2/).waitFor();
          await panel.getByText("预览去重版本").click();
          assert.equal(await panel.getByLabel("去重预览").inputValue(),"示例");
          await panel.getByText("清空正文").click();
        }
        if(key==="settings"){
          await panel.getByLabel("事件保留天数").selectOption("180");
          await panel.getByText(/按序号最多 500 条/).waitFor();
          assert.equal(await panel.getByText("管理配置 →").count(),5);
          await panel.getByText("当前会话",{exact:true}).waitFor();
          const filter=panel.getByLabel("筛选登录账号");
          await filter.fill("admin");
          await panel.getByText("当前会话",{exact:true}).waitFor();
          await panel.getByText(/路由策略历史/).waitFor();
          await panel.getByText(/顺序扫描读取行数/).click();
          await panel.getByText(/自统计重置起累计/).waitFor();
        }
        if (key === "cockpit") {
          await panel.getByText("实时服务拓扑",{exact:true}).waitFor();
          await panel.getByText(/条规则 · 每 15 秒更新/).waitFor();
          await panel.getByText("缓存与路由收益 · 近 24 小时").waitFor();
          assert.equal(await panel.locator(".path-node").count(),5);
          const hours = panel.getByRole("group",{name:"每小时指标"});
          await hours.waitFor();
          assert.equal(await hours.getByRole("button").count(),24);
          for(const label of ["错误量","缓存命中","P95 耗时","请求量"]) {
            await panel.locator(".ant-segmented").getByText(label,{exact:true}).click();
            await hours.getByRole("button").last().click();
            assert.equal(await hours.getByRole("button").last().getAttribute("aria-pressed"),"true");
            assert((await hours.getByRole("button").last().getAttribute("aria-label")).includes(label));
          }
          await panel.getByText("生成费用 · 全部项目").waitFor();
          await panel.getByText(/在线工作节点/).first().waitFor();
          const trends = page.waitForResponse(r=>r.url().endsWith("/governance/trends") && r.ok());
          await panel.getByText("刷新分析").click();
          await trends;
          await panel.getByLabel("运行健康评分",{exact:true}).waitFor();
          await panel.getByText(/当前项目 · 最近请求/).waitFor();
          await panel.getByText(/供应商前缀缓存折扣/).waitFor();
          for(const [value,label] of [["15","15 分钟"],["60","1 小时"],["10080","7 天"],["43200","30 天"],["1440","24 小时"]]){
            await panel.getByLabel("分析窗口").selectOption(value);
            await panel.getByText("近 "+label+" · 流量趋势").waitFor();
            assert.equal(await panel.locator(".hour-bars button").count(),24);
            assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width,label);
          }
          await panel.getByText("全屏大屏").click();
          await panel.getByText("退出全屏").waitFor();
          assert(await page.evaluate(()=>!!document.fullscreenElement));
          assert(await page.evaluate(()=>document.fullscreenElement.scrollWidth===document.fullscreenElement.clientWidth));
          if(await panel.locator(".live-alerts .ant-tag-red").count())
            assert(Number(await panel.locator(".score-line meter").getAttribute("value"))<=75);
          await panel.getByText("退出全屏").click();
          await panel.getByText("全屏大屏").waitFor();
          const next = page.waitForResponse(r=>r.url().endsWith("/governance/cockpit") && r.ok());
          await panel.getByText("刷新业务数据").click();
          await next;
          await panel.getByLabel("运维问题").fill("哪个模型最慢");
          await panel.getByLabel("运维问题").press("Enter");
          await panel.locator(".insight-result").getByText(/P95|没有成功|暂无决策/).waitFor();
          assert.equal(await panel.locator(".heat-week button").count(),168);
          await panel.locator(".heat-week button").first().click();
          await panel.getByLabel("模拟可用性目标").selectOption("99.95");
          await panel.locator(".insight-result").getByText(/99.95% 目标|暂无决策/).waitFor();
          await panel.getByText("深色主题").click();
          await panel.getByText("浅色主题").click();
          assert.equal(await panel.getByLabel("模拟可用性目标").inputValue(),"99.95");
          await panel.getByLabel("排行排序").selectOption("p95");
          const playback=panel.getByLabel("回放时间");
          if(await playback.count())await playback.press("Home");
          await panel.getByText("自定义驾驶舱").click();
          await panel.getByRole("checkbox",{name:"近期请求"}).uncheck();
          assert.equal(await panel.getByText(/当前项目 · 最近请求/).count(),0);
          await panel.getByText("恢复默认布局").click();
          await panel.getByText("自定义驾驶舱").click();
          await panel.getByLabel("大屏轮播").selectOption("10");
          await panel.getByText(/下一屏/).click();
          await panel.getByText(/实时调用拓扑/).waitFor();
          await panel.getByLabel("大屏轮播").selectOption("0");
        }
        if (key === "diagnosis") {
          await panel.getByText("故障知识库 · 当前项目").waitFor();
          const evidence=panel.getByLabel("关联异常请求");
          if(await evidence.count()){
            await evidence.selectOption({index:1});
            await panel.getByText(/仅看同类请求/).waitFor();
            assert(await panel.getByText("记录结论").isDisabled());
          }
          await panel.getByText("当前项目 · 故障线索").waitFor();
          await panel.getByLabel("处置手册").selectOption("access");
          await panel.getByText(/不要直接扩大权限/).first().waitFor();
          await panel.getByLabel("处置手册").selectOption("");
          const first = panel.locator(".evidence details").first();
          if (await first.count()) {
            await first.locator("summary").click();
            await first.getByText(/请求编号/).waitFor();
          }
        }
        if (key === "profiles")
          await panel.getByText("gpt-4.1", { exact: true }).first().waitFor();
        if(key==="developer"){
          await panel.getByLabel("沙箱请求体").fill("{");
          await panel.getByText(/无法解析 JSON/).waitFor();
          await panel.getByText("还原示例").click();
          await panel.getByText(/基础格式通过/).waitFor();
          await panel.getByLabel("HTTP 状态").selectOption("409");
          await panel.getByText(/核对请求正文/).waitFor();
        }
        if(key==="sdk")for(const file of ["nexus_client.mjs","nexus_client.go","NexusClient.java"]){
          const pending=page.waitForEvent("download");
          await panel.getByText("下载 "+file).click();
          const download=await pending;
          assert.equal(download.suggestedFilename(),file);
          await download.delete();
        }
        if (["developer", "sdk"].includes(key))
          assert((await panel.innerText()).includes("127.0.0.1:19220"));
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
  await closeBrowser();
}
