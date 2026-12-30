// 服务端使用。发送前固定能力和请求字节，不在前端保存项目密钥。
type Cap = {protocolVersion?:number; id:string; task:string; stream:boolean; tools:boolean; maxOutputTokens:number; maxUserBytes:number; maxBodyBytes:number}
type Message = {role:string; content?:string; tool_calls?:{id:string}[]; tool_call_id?:string}
type Chat = {model:string; user?:string; stream?:boolean; max_tokens?:number; messages:Message[];
  stream_options?:{include_usage:boolean}; tools?:unknown[]; response_format?:object}
const encoder = new TextEncoder()
const params = new Set(["model","user","stream","max_tokens","messages","tools","response_format","stream_options"])

function known(cap:Cap) {
  return typeof cap.id==="string" && !!cap.id && typeof cap.task==="string" && !!cap.task &&
    typeof cap.stream==="boolean" && typeof cap.tools==="boolean" &&
    [cap.maxBodyBytes,cap.maxOutputTokens,cap.maxUserBytes].every(n=>Number.isInteger(n) && n>=1 && n<=2147483647)
}

export function validate(cap:Cap, req:Chat) {
  if (!known(cap) || ("protocolVersion" in cap && cap.protocolVersion!==1)) throw Error("CAPABILITY")
  const max = req.max_tokens ?? 128
  if (Object.keys(req).some(k=>!params.has(k)) || cap.task!=="chat" || req.model!==cap.id ||
      typeof (req.user ?? "")!=="string" || encoder.encode(req.user??"").length>Math.min(128,cap.maxUserBytes) ||
      !Number.isInteger(max) || max<1 || max>cap.maxOutputTokens || (req.stream && !cap.stream) ||
      (req.tools && (!cap.tools || !Array.isArray(req.tools) || !req.tools.length)) ||
      (req.stream_options && (!req.stream || req.stream_options.include_usage!==true || Object.keys(req.stream_options).length!==1)) ||
      !Array.isArray(req.messages) || !req.messages.length) throw Error("UNSUPPORTED")
  const pending = new Set<string>()
  for (const m of req.messages) {
    if (m.role==="tool") {
      if (!m.tool_call_id || !pending.delete(m.tool_call_id)) throw Error("ORPHAN_TOOL")
    } else if (pending.size) throw Error("MISSING_TOOL")
    else if (m.tool_calls) {
      if (!cap.tools || m.role!=="assistant") throw Error("TOOL_CALLS")
      for (const call of m.tool_calls) {
        if (!call.id || pending.has(call.id)) throw Error("TOOL_CALLS")
        pending.add(call.id)
      }
    }
  }
  const body = JSON.stringify(req)
  if (pending.size || encoder.encode(body).length>cap.maxBodyBytes) throw Error("BODY")
  return body
}

export class Client {
  constructor(private origin:string, private project:number, private key:string) {
    const u = new URL(origin)
    if (u.origin!==origin || !(u.protocol==="https:" || (u.protocol==="http:" && u.hostname==="127.0.0.1")) ||
        !key || !Number.isSafeInteger(project) || project<1) throw Error("CONFIG")
  }

  discover() { return this.send("capabilities") }

  lookup(operation:string, id?:string) {
    if (id && !/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id)) throw Error("REQUEST_ID")
    return this.send("requests/"+(id||"by-key"), operation)
  }

  chat(cap:Cap, req:Chat, operation:string, receive?:(frame:unknown)=>boolean|void) {
    if (!operation || Boolean(req.stream)!==Boolean(receive)) throw Error("OPERATION_OR_RECEIVER")
    return this.send("chat/completions", operation, validate(cap,req), receive)
  }

  private async send(path:string, operation?:string, body?:string, receive?:(frame:unknown)=>boolean|void) {
    const headers = new Headers({"Authorization":"Bearer "+this.key, "X-Expected-Project":String(this.project),
      "Content-Type":"application/json"})
    if (operation!==undefined) {
      if (!/^[a-zA-Z0-9._:-]{1,128}$/.test(operation)) throw Error("OPERATION")
      headers.set("Idempotency-Key",operation)
    }
    const cancel = new AbortController()
    const timeout = setTimeout(()=>cancel.abort(),20000)
    try {
      const res = await fetch(this.origin+"/v1/"+path,{headers,body,method:body?"POST":"GET",redirect:"error",signal:cancel.signal})
      const meta = {status:res.status,requestId:res.headers.get("X-Original-Request-Id")||res.headers.get("X-Request-Id"),
        model:res.headers.get("X-Nexus-Model"),revision:res.headers.get("X-Route-Revision")}
      if (res.status!==200) return {...meta,state:[404,409].includes(res.status)||res.status>=500?"PENDING":"REJECTED"}
      if (!res.body) return {...meta,state:"PENDING"}
      const reader = res.body.getReader()
      const decoder = new TextDecoder("utf-8",{fatal:true})
      let buffer="", size=0, usage:unknown
      while (true) {
        const {value,done} = await reader.read()
        if (done) break
        size+=value.length
        if (size>8388608) return {...meta,state:"PENDING"}
        buffer+=decoder.decode(value,{stream:true})
        if (!receive) continue
        const lines = buffer.split("\n")
        buffer=lines.pop()!
        for (const line of lines) {
          if (!line.startsWith("data:")) continue
          const raw=line.slice(5).trim()
          if (raw==="[DONE]") return {...meta,state:"RECEIVED",usage}
          const frame=JSON.parse(raw)
          if (frame.error) return {...meta,state:"PENDING"}
          if (frame.usage) usage=frame.usage
          if (receive(frame)===false) return {...meta,state:"CANCELED"}
        }
      }
      if (receive) return {...meta,state:"PENDING"}
      const data=JSON.parse(buffer+decoder.decode())
      const state=path.startsWith("requests/")?data.status:"RECEIVED"
      return {...meta,data,state:!state||["UNKNOWN","UNCONFIRMED"].includes(state)?"PENDING":state}
    } catch {
      return {state:"PENDING"}
    } finally {
      clearTimeout(timeout)
      cancel.abort()
    }
  }
}

export function estimate(tokens:bigint, outputLimit:bigint,
  rate:{revision:string;input:bigint;output:bigint}|null, extraNano=0n) {
  if (!rate) return {state:"UNKNOWN"}
  if (!rate.revision || [tokens,outputLimit,rate.input,rate.output,extraNano].some(n=>n<0n)) throw Error("RATE")
  const value=(tokens*rate.input+outputLimit*rate.output+999999n)/1000000n
  return {state:"ESTIMATED",revision:rate.revision,nanoUsd:String(value+extraNano)}
}

export function checkMigration(oldCap:Cap|null,newCap:Cap|null,fixtures:Chat[]) {
  if (!fixtures.length || !oldCap || !newCap ||
      [oldCap,newCap].some(c=>!known(c) || !Number.isInteger(c.protocolVersion))) return "UNVERIFIED"
  try { for (const req of fixtures) validate(oldCap,req) } catch { return "UNVERIFIED" }
  try { for (const req of fixtures) validate(newCap,req) } catch { return "BLOCKED" }
  return "COMPATIBLE"
}
