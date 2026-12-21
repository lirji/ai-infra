// 浏览器复制标签页时会复制 sessionStorage。每次新登录都生成独立的协调号，与身份和凭据无关。
const scopeKey = "nexus.poll"
const interval = () => 8000 + Math.random()*1200
const maxAge = 25000

export function newPollScope(){
  sessionStorage.removeItem(scopeKey)
  if (typeof globalThis.crypto?.randomUUID==="function") sessionStorage.setItem(scopeKey,crypto.randomUUID())
}

export type SessionPoller = {
  changed: () => void
  exit: () => void
  stop: () => void
}

/** 提示只用于安排下一次请求。任何页面需要新权限时都必须重新访问服务器。 */
export function pollPermissions(refresh:()=>Promise<void>, verifiedAt:()=>number, logout:()=>void):SessionPoller {
  const scope = sessionStorage.getItem(scopeKey)
  const name = "nexus.poll."+scope
  let channel:BroadcastChannel|undefined
  let timer:number|undefined
  let active = true
  let receiving = false
  const schedule = (ms=interval()) => {
    window.clearTimeout(timer)
    if (active && !document.hidden) timer=window.setTimeout(tick,ms)
  }
  const send = (value:"refresh"|"checked"|"exit") => {
    if (active) channel?.postMessage(value)
  }
  const check = async (share:boolean) => {
    if (!active) return
    await refresh()
    if (share) send(verifiedAt()?"checked":"refresh")
    schedule()
  }
  async function tick(){
    if (!active || document.hidden) return
    // 失联、复核失败或本页连续 25 秒未经核验时自行检查，任何消息都不能延长凭据寿命。
    const at=verifiedAt()
    if (!channel || !at || Date.now()-at>=maxAge || !navigator.locks) return check(false)
    try {
      await navigator.locks.request(name,{ifAvailable:true},async lock=>{
        if (!active) return
        if (lock) await check(true)
        else {
          // 其他页关闭或锁持有者失联时不必一直等待。正常检查回执会取消该次兜底。
          window.clearTimeout(timer)
          timer=window.setTimeout(()=>{if(!document.hidden)void check(false)},1500)
        }
      })
    } catch {
      // 某些浏览器提供了 API 但在当前上下文禁止加锁。
      if (active) await check(false)
    }
  }
  async function onMessage(event:MessageEvent<unknown>){
    if (!active) return
    if (event.data==="exit") return logout()
    if (event.data==="refresh" && !receiving) {
      receiving=true
      try { await check(false) } finally { receiving=false }
    } else if (event.data==="checked" && navigator.locks && !document.hidden) {
      const at=verifiedAt()
      const remaining=maxAge-(Date.now()-at)
      if (at && remaining>0 && remaining<=maxAge) schedule(Math.min(interval(),remaining))
    }
  }
  try {
    if (scope && /^[0-9a-f-]{36}$/.test(scope)) {
      channel=new BroadcastChannel(name)
      channel.onmessage=onMessage
    }
  } catch { /* 保留本页轮询和聚焦核验 */ }
  const focus = () => {
    if (active && !document.hidden) void check(false)
  }
  const visibility = () => document.hidden ? schedule() : focus()
  window.addEventListener("focus",focus)
  document.addEventListener("visibilitychange",visibility)
  schedule()
  return {
    changed:()=>{ if (!receiving) send("refresh") },
    exit:()=>send("exit"),
    stop:()=>{
      active=false
      window.clearTimeout(timer)
      channel?.close()
      window.removeEventListener("focus",focus)
      document.removeEventListener("visibilitychange",visibility)
    }
  }
}
