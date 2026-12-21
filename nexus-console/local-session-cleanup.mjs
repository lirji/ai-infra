// 只接收本次独立浏览器新签发的本机会话。页面已关闭或主动清空 Cookie，仍能在 finally 中撤销。
const origins = new Set(["http://127.0.0.1:19104","http://127.0.0.1:19204"]);
const session = "/admin/v1/session";

async function issued(response, origin) {
  const values = await response.headerValues("set-cookie");
  const matches = values.map(value => /^nexus_sid_([a-f0-9]{48})=([a-f0-9]{48});/i.exec(value)).filter(Boolean);
  if (matches.length !== 1) throw Error();
  const [,id,secret] = matches[0];
  return {origin,id,secret};
}

async function release({origin,id,secret}) {
  async function status(method,path) {
    const response=await fetch(origin+path, {
      method, redirect:"error", signal:AbortSignal.timeout(6000),
      headers:{"X-Nexus":"console", Authorization:"Nexus "+id, Cookie:"nexus_sid_"+id+"="+secret},
    });
    await response.body?.cancel();
    return response.status;
  }
  // 已完成退出时不重复发送删除。只有服务端仍接受本轮凭据时才撤销，再验证旧配对无法重放。
  const probe=()=>status("GET","/admin/v1/identity");
  const before=await probe();
  if (before===401) return false;
  if (before!==200 || await status("DELETE",session)!==204 || await probe()!==401) throw Error();
  return true;
}

export function localSessionCleanup(browser) {
  const pending=[];
  browser.on("context", context => context.on("response", response => {
    const {origin,pathname}=new URL(response.url());
    if (origins.has(origin) && pathname===session && response.request().method()==="POST" && response.status()===200)
      pending.push(issued(response,origin).catch(()=>null));
  }));
  return async function close() {
    try {
      await browser.close();
    } finally {
      // 不保留任何 Cookie 文件，也不将原始响应、请求或认证头带入错误信息。
      let failed=0, removed=0;
      for (const item of pending) {
        try {
          if (await release(await item)) removed++;
        } catch {
          failed++;
        }
      }
      pending.length=0;
      if (failed) throw Error("有 "+failed+" 个测试会话未能确认回收");
      return removed;
    }
  };
}
