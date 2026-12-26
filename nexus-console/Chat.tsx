import React, {useState,useRef,useEffect} from "react";
import {Button,Checkbox,Input,Segmented,Select,Space,Spin} from "antd";
import {Send} from "lucide-react";
import {SessionPanel} from "./Workbench";
import {Batch,reason} from "./Batch";
import sqlProfile from "./sql-profile.json";
import type {Route} from "./Workspace";

const AssistantTools=React.lazy(async()=>({default:(await import("./AssistantTools")).AssistantTools}))
export default function Chat({
  live,
  p,
  route,
  ready,
  refresh,
}: {
  p: number;
  route: Route;
  live: boolean;
  ready: boolean;
  refresh: () => void;
}) {
  const singleOnly=["deepseek","gemini","anthropic"].includes(route.provider)
  const [mode, setMode] = useState(singleOnly?"单次":"流式");
  const [auto, setAuto] = useState(false);
  const [scalar,setScalar]=useState(false);
  const [multi,setMulti]=useState(false);
  const [turns,setTurns]=useState<{role:string;content:string}[]>([]);
  const [template,setTemplate]=useState(false);
  const [vector,setVector]=useState(false);
  const [cache, setCache] = useState(false);
  const [text, input] = useState("你好"),
    [key, setKey] = useState(""),
    [out, output] = useState(""),
    [info, setInfo] = useState(""),
    [busy, setBusy] = useState(false);
  const [pin,setPin]=useState("")
  const [session,reset]=useState(0)
  const [sessionName,nameSession]=useState<string>(()=>crypto.randomUUID())
  const [recall,enableRecall]=useState(false)
  const [compress,enableCompress]=useState(false)
  const [budget,setBudget]=useState(2048)
  const [compression,showCompression]=useState("")
  const [endUser,setEndUser]=useState("")
  const adaptive=live&&p===1&&multi&&compress&&!scalar&&!template
  let messages=scalar?[{role:"system",content:sqlProfile.system},{role:"user",content:sqlProfile.prefix+text}]:[...(multi?turns:[]),{role:"user",content:pin?"以下为用户审核的背景资料，仅供参考："+JSON.stringify(pin)+"\n当前问题："+text:text}];
  let retained=!adaptive&&messages.length>9?[...messages.slice(0,2),...messages.slice(-7)]:messages;
  const tooLong=!adaptive&&live&&retained.reduce((n,m)=>n+new TextEncoder().encode(m.content).length,0)>16384;
  function remember(answer:string){
    if(multi&&answer)setTurns([...retained,{role:"assistant",content:answer}]);
  }
  const ref = useRef<AbortController | null>(null);
  useEffect(() => () => ref.current?.abort(), []);
  async function run() {
    const a = new AbortController();
    ref.current = a;
    setBusy(true);
    output("");
    setInfo("正在连接…");
    try {
      const resp = await fetch("/v1/chat/completions", {
        method: "POST",
        signal: a.signal,
        headers: {
          "X-Expected-Project": String(p),
          Authorization: "Bearer " + key,
          ...(endUser.trim()?{"X-Nexus-User":endUser.trim()}:{}),
          "X-Nexus-Context": adaptive?"auto":multi?"window":"off",
          ...(adaptive?{"X-Nexus-Budget":String(budget),"X-Nexus-Session":sessionName,"X-Nexus-Recall":recall?"on":"off"}:{}),
          "X-Nexus-Prompt": template?"active":"off",
          "X-Nexus-Route": auto ? "auto" : "default",
          "X-Nexus-Cache": cache && !pin && mode === "单次" ? (vector?"vector":"semantic") : "off",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          model: "nexus-chat",
          stream: mode === "流式",
          max_tokens: scalar?384:live ? 1024 : ["openai", "bailian","deepseek","gemini","anthropic"].includes(route.provider) ? 32 : 128,
          messages,
        }),
      });
      if(adaptive&&resp.ok)showCompression(" 输入 "+resp.headers.get("X-Context-Before")+" → "+resp.headers.get("X-Context-After")+" Token · 已覆盖 "+resp.headers.get("X-Context-Covered")+" 轮 · "+(resp.headers.get("X-Summary-Id")?"新增付费摘要":resp.headers.get("X-Context-Covered")==="0"?"无需摘要":"复用摘要"))
      if (!resp.ok || !resp.body)
        throw Error(
          resp.status === 401
            ? "密钥无效或尚未同步"
            : "请求失败 · " + resp.status,
        );
      const routeInfo =
        "v" +
        resp.headers.get("X-Route-Revision") +
        " · " +
        reason(resp.headers.get("X-Route-Reason"))+(multi?" · 裁剪 "+resp.headers.get("X-Context-Dropped-Bytes")+" 字节":"")+(template?" · 提示词 v"+resp.headers.get("X-Prompt-Version"):"");
      if (mode === "单次") {
        const data = await resp.json();
        output(data.choices[0].message.content);
        if(scalar){
          const valid=data.choices[0].finish_reason==="stop"&&/^-?(0|[1-9][0-9]*)$/.test(data.choices[0].message.content.trim());
          setInfo(routeInfo+(valid?" · 整数格式通过，数值未经数据库验证":" · 格式不符或回答截断，未自动重试"));
          return;
        }
        if(data.choices[0].finish_reason==="stop")remember(data.choices[0].message.content);
        const sim=resp.headers.get("X-Vector-Similarity");
        const tokens=resp.headers.get("X-Embedding-Tokens");
        const saved = resp.headers.get("X-Saved-Nanousd");
        setInfo(
          routeInfo + (sim?" · 向量相似度 "+sim:"")+(tokens?" · 嵌入 "+tokens+" Token":"")+(resp.headers.get("X-Cache-Source")==="fallback"?" · 向量未启用或不匹配":"") +
            (resp.headers.get("X-Nexus-Cache") === "hit"
              ? " · 缓存命中 · 节省 " +
                resp.headers.get("X-Saved-Tokens") +
                " Token" +
                (saved ? " · 约 $" + (Number(saved) / 1e9).toFixed(9) : "")
              : cache
                ? " · 缓存未命中"
                : " · 已完成"),
        );
        return;
      }
      const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
      let answer="",complete=false;
      let pending = "",
        done = false;
      setInfo("生成中");
      for (;;) {
        const chunk = await reader.read();
        if (chunk.done) break;
        const blocks = (pending + chunk.value).split("\n\n");
        pending = blocks.pop()!;
        for (const block of blocks) {
          const data = block.slice(6);
          if (data === "[DONE]") done = true;
          else {
            const choice=JSON.parse(data).choices[0];
            const value = choice?.delta.content || "";
            answer+=value;
            if(choice?.finish_reason==="stop")complete=true;
            output((old) => old + value);
          }
        }
      }
      if(done&&complete)remember(answer);
      setInfo(done ? "已完成 · " + routeInfo : "上游中断");
    } catch (e) {
      setInfo(a.signal.aborted ? "已取消" : (e as Error).message);
    } finally {
      setBusy(false);
      refresh();
    }
  }
  return (
    <section className="playground">
      <div className="modelBar">
        <h2>nexus-chat <span>→</span> {route.model}</h2>
        <span>v{route.revision}</span>
      </div>
      <p id="sendScope" className={live?"chargeNotice":""}>
        输入当前项目的推理密钥。
        {live ? "消息将发送至 OpenAI 并计费。输入最多 16 KiB，本页最多输出 1024 Token。" : route.provider === "mock"
          ? "模拟渠道将返回固定文本，输入 !slow 可测试取消。"
          : ["ollama", "vllm", "sglang"].includes(route.provider)
            ? "自托管渠道 " + route.provider + "，消息发送至本机模型服务。"
            : "当前渠道为 " +
              route.provider +
              "，提交将外发并可能计费。限单条消息 512 字节，最多输出 32 Token。"}
      </p>
      <div className="debugInputs">
      <div><label htmlFor="debugKey">项目密钥</label>
      <Input.Password id="debugKey" aria-describedby="sendScope"
        placeholder="项目密钥 nx_…"
        value={key}
        disabled={busy}
        onChange={(e) => {reset(n=>n+1);nameSession(crypto.randomUUID());enableRecall(false);setPin("");setTurns([]);showCompression("");output("");setInfo("");setEndUser("");setKey(e.target.value)}}
        autoComplete="off"
      />
      </div>
      {live&&mode!=="批量"&&<div><label htmlFor="debugUser">终端用户代号（可选）</label><Input id="debugUser" placeholder="终端用户代号（可选，仅用于成本归属）" maxLength={64} value={endUser} disabled={busy} onChange={e=>setEndUser(e.target.value.replace(/[^a-zA-Z0-9_.-]/g,""))}/></div>}
      </div>
      <div className="debugModes">
      <Space wrap size={[16,10]}>
        <Segmented
          disabled={busy}
          options={[
            ...(singleOnly?[]:["流式"]),
            "单次",
            ...(route.provider === "mock" || route.provider === "openai"
              ? ["批量"]
              : []),
          ]}
          value={mode}
          onChange={(v) => {
            setTurns([]);showCompression("");setMulti(false);setScalar(false);setPin("");setMode(String(v));
            output("");
            setInfo("");
          }}
        />
        <Checkbox
          disabled={busy||scalar}
          checked={auto}
          onChange={(e) => setAuto(e.target.checked)}
        >
          智能路由
        </Checkbox>
        {live&&mode==="单次"&&<Checkbox checked={scalar} disabled={busy} onChange={e=>{
          setPin("");setScalar(e.target.checked);setTurns([]);showCompression("");setMulti(false);setAuto(false);setCache(false);setTemplate(false);setInfo("");output("");
        }}>SQL 整数结果</Checkbox>}
        {live&&mode!=="批量"&&!scalar&&<Checkbox disabled={busy} checked={multi} onChange={e=>{setTurns([]);showCompression("");setCache(false);setMulti(e.target.checked)}}>多轮窗口</Checkbox>}
        {live && mode!=="批量" && !scalar && <Checkbox disabled={busy} checked={template} onChange={e=>{setTurns([]);showCompression("");setTemplate(e.target.checked);setCache(false)}}>使用已发布提示词（关闭缓存）</Checkbox>}
        {mode !== "流式" && !template && !multi && !scalar && (
          <Checkbox
            disabled={busy}
            checked={cache}
            onChange={(e) => setCache(e.target.checked)}
          >
            语义缓存
          </Checkbox>
        )}
        {mode==="单次"&&cache&&<Checkbox checked={vector} disabled={busy} onChange={e=>setVector(e.target.checked)}>向量匹配</Checkbox>}
      </Space>
      </div>
      {mode==="单次"&&cache&&vector&&<p>试发“什么是连续批处理？”和“连续批处理是什么？”。启用在线嵌入时，符合条件的定义问句会发往 OpenAI 并单独计费。</p>}
      {scalar&&<p>只输入预期返回一个整数的公开 PostgreSQL 查询。文本会发往 OpenAI，最多输出 384 Token。此模式不执行 SQL，只检查整数格式。请用数据库核对数值。</p>}

      {live&&p===1&&multi&&!template&&<p><Checkbox checked={compress} disabled={busy} onChange={e=>enableCompress(e.target.checked)}>超限自动摘要</Checkbox>输入预算 <Select disabled={busy} value={budget} options={[512,1024,2048,4096,8192].map(value=>({value,label:value+" Token"}))} onChange={setBudget}/> 启用后按密钥和会话保存明确声明的偏好。超出预算或 32 条消息时调用 OpenAI 摘要，单独计费。{adaptive&&compression}</p>}
      {adaptive&&<><Checkbox disabled={busy} checked={recall} onChange={e=>enableRecall(e.target.checked)}>自动关联同密钥已保存的向量记忆（另计嵌入费用）</Checkbox>
      {!busy&&<SessionPanel key={session} token={key} name={sessionName} setName={x=>{nameSession(x);setTurns([]);showCompression("");setPin("")}}/>}</>}
      {multi&&<p>已保留 {turns.length/2} 轮。{adaptive?"服务端保留最近完整轮次、摘要与明确偏好。":"发送时保留首轮和最近三轮，较早的中间信息会丢失。"}更换密钥、模式或提示词会清空历史。<Button disabled={busy} size="small" onClick={()=>{setTurns([]);showCompression("")}}>清空历史</Button></p>}
      {auto && (
        <p>
          仅灰度候选组可按复杂度、成本与近期延迟选模。其他请求沿用固定版本。
        </p>
      )}
      {cache && mode !== "流式" && (
        <p>
          同密钥、同版本下复用 5
          分钟内的常见定义问答或相同输入。请勿用于实时数据。
        </p>
      )}
      {mode === "批量" ? (
        <Batch
          token={key}
          p={p}
          ready={ready}
          live={live}
          paid={route.provider === "openai"}
          auto={auto}
          cache={cache}
        />
      ) : (
        <>
          {tooLong && <p role="alert">消息超过 16 KiB，请缩短后发送。</p>}
          <label htmlFor="debugMessage">{scalar?"SQL 查询":"用户消息"}</label>
          <Input.TextArea id="debugMessage"
            style={{ marginBottom:16 }}
            rows={4}
            value={text}
            onChange={(e) => input(e.target.value)}
          />
          {live&&p===1&&!scalar&&<React.Suspense fallback={<Spin/>}><AssistantTools key={session} pin={pin} setPin={setPin} token={key} turns={turns} text={text} disabled={busy||!ready}/></React.Suspense>}
          <div className="sendBar">
          <small>{!ready?"当前路由尚不可用":!key?"请填写项目密钥":!text.trim()?"请输入消息":null}</small>
          {busy ? (
            <Button onClick={() => ref.current?.abort()}>停止生成</Button>
          ) : (
            <Button
              type="primary"
              icon={<Send size={15} />}
              disabled={!ready || !key || !text.trim() || (tooLong)}
              onClick={run}
            >
              发送请求
            </Button>
          )}
          </div>
          <div className="result" aria-live="polite">
            <small>{info || "等待请求"}</small>
            <p>{out}</p>
          </div>
        </>
      )}
    </section>
  );
}
