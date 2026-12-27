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
  recheck: () => void
  exit: () => void
  stop: () => void
}

/** 提示只用于安排下一次请求。任何页面需要新权限时都必须重新访问服务器。 */
export function pollPermissions(refresh:()=>Promise<void>, cancel:()=>void,
                                verifiedAt:()=>number, logout:()=>void):SessionPoller {
  const scope = sessionStorage.getItem(scopeKey)
  const name = "nexus.poll."+scope
  let channel:BroadcastChannel|undefined
  let timer:number|undefined
  let active = true
  let receiving = false
  let generation=0
  let recheckTimer:number|undefined
  const schedule = (ms=interval()) => {
    window.clearTimeout(timer)
    if (active && !document.hidden) timer=window.setTimeout(tick,ms)
  }
  const send = (value:"refresh"|"checked"|"exit") => {
    if (active) channel?.postMessage(value)
  }
  const check = async (share:boolean) => {
    if (!active || recheckTimer!==undefined) return
    const current=generation
    await refresh()
    // 已作废的请求不能再发出“刚刚验证过”的提示，也不能重置新一轮计时器。
    if (!active || current!==generation) return
    // 临时故障既不代表已验证，也不代表权限变化。让其他页沿用自己的复核时限。
    if (share && verifiedAt()) send("checked")
    schedule()
  }
  // 降权信号可能抵达正在等待旧快照的页面。先取消此前的查询，再合并同批信号。
  // 新查询发出后若再次变更，仍须作废它，不能沿用上一轮授权或到期时间。
  function recheck(fromPeer=false){
    if (!active) return
    if (recheckTimer!==undefined) {
      receiving=receiving && fromPeer
      return
    }
    window.clearTimeout(wake)
    wake=undefined
    const current=++generation
    receiving=fromPeer
    window.clearTimeout(timer)
    cancel()
    recheckTimer=window.setTimeout(async()=>{
      recheckTimer=undefined
      try { await check(false) } finally { if (current===generation) receiving=false }
    },25)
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
    if (event.data==="refresh") {
      recheck(true)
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
  // 恢复前台时 visibilitychange、focus 和 pageshow 往往连发。只合并同一批唤醒，
  // 权限变更通知仍独立取消旧请求并立即复核。
  let wake:number|undefined
  const focus = () => {
    if (!active || document.hidden || wake!==undefined) return
    window.clearTimeout(timer)
    wake=window.setTimeout(()=>{
      wake=undefined
      if (active && !document.hidden) void check(false)
    },32)
  }
  const visibility = () => {
    if (!document.hidden) return focus()
    window.clearTimeout(wake)
    wake=undefined
    schedule()
  }
  window.addEventListener("focus",focus)
  document.addEventListener("visibilitychange",visibility)
  schedule()
  return {
    changed:()=>{ if (!receiving) send("refresh") },
    recheck:()=>recheck(),
    exit:()=>send("exit"),
    stop:()=>{
      active=false
      window.clearTimeout(timer)
      window.clearTimeout(recheckTimer)
      window.clearTimeout(wake)
      channel?.close()
      window.removeEventListener("focus",focus)
      document.removeEventListener("visibilitychange",visibility)
    }
  }
}
