// 阻塞一次真实复核。先捕获旧权限，只有测试明确放行后才允许这次响应抵达。
export async function pendingIdentity(tab,root,identity){
  const url=root+"admin/v1/tenancy"
  const snapshot=structuredClone(identity)
  let release,finished
  const pending=new Promise(resolve=>{release=resolve})
  const done=new Promise(resolve=>{finished=resolve})
  await tab.route(url,async route=>{
    try {
      await pending
      await route.fulfill({json:snapshot,headers:{"X-Nexus-Expires":"2099-01-01T00:00:00Z"}})
    } finally { finished() }
  },{times:1})
  const started=tab.waitForRequest(url,{timeout:2500})
  await tab.evaluate(()=>window.dispatchEvent(new Event("focus")))
  await started
  return async()=>{release();await done}
}
