// 阻塞一次真实复核。先捕获旧权限，只有测试明确放行后才允许这次响应抵达。
export async function pendingIdentity(tab,root,identity){
  const url=root+"admin/v1/tenancy"
  const snapshot=structuredClone(identity)
  // 请求事件可能来自拦截器安装前已发出的请求。等待本次路由实际持有响应，避免误放行后无限等待。
  let release,finished,intercepted
  const started=new Promise(resolve=>{intercepted=resolve})
  const pending=new Promise(resolve=>{release=resolve})
  const done=new Promise(resolve=>{finished=resolve})
  await tab.route(url,async route=>{
    try {
      intercepted()
      await pending
      await route.fulfill({json:snapshot,headers:{"X-Nexus-Expires":"2099-01-01T00:00:00Z"}})
    } finally { finished() }
  },{times:1})
  await tab.evaluate(()=>window.dispatchEvent(new Event("focus")))
  async function bounded(step){
    let timer
    try{
      await Promise.race([step,new Promise((_,reject)=>{
        timer=setTimeout(()=>reject(Error("等待权限复核拦截器超时")),5000)
      })])
    }finally{clearTimeout(timer)}
  }
  try{await bounded(started)}catch(error){release();throw error}
  return async()=>{release();await bounded(done)}
}
