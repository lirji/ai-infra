import {useRef,useState} from "react";
import {Button} from "antd";

type Props = {base:string; revision:number; parent:string; select:(body:string)=>void};

async function fingerprint(text:string) {
  const bytes=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes),v=>v.toString(16).padStart(2,"0")).join("");
}

function variables(text:string) {
  const pattern=/\{\{[A-Za-z_][A-Za-z0-9_]{0,39}\}\}/g;
  if (/\{\{|\}\}/.test(text.replace(pattern,""))) throw Error();
  return (text.match(pattern)??[]).sort().join(",");
}

// 只将本地比对通过的正文送往可编辑模板。摘要仅核一致性，文件没有授权能力。
export function DraftImport({base,revision,parent,select}:Props) {
  const [body,preview]=useState("");
  const [message,report]=useState("");
  const request=useRef(0);
  const input=useRef<HTMLInputElement>(null);
  async function read(file:File) {
    const ticket=++request.current;
    preview("");
    report("正在核对项目、父版本和正文…");
    try {
      if (file.size>16384) throw Error();
      const packet=JSON.parse(await file.text()),draft=packet.result;
      if (packet.schema!=="expansion-result/1" || packet.kind!=="prompt-draft/1" ||
          packet.releaseAllowed!==false || packet.decision!=="HOLD" || !Number.isSafeInteger(packet.project) ||
          !base.endsWith("/projects/"+packet.project) || draft.revision!==revision ||
          draft.state!=="DRAFT" || draft.decision!=="HOLD" ||
          typeof draft.body!=="string" || !draft.body.trim() || draft.body.length>1200 ||
          draft.parent!==await fingerprint(parent) || draft.selected!==await fingerprint(draft.body) ||
          draft.parent===draft.selected || variables(draft.body)!==variables(parent)) throw Error();
      const lines=draft.body.split("\n"),before=parent.split("\n");
      if(lines.length!==6 || before.length!==6 || !lines[5].startsWith("[instruction] ") ||
         !before[5].startsWith("[instruction] ") || /[\r\u2028\u2029\u0000]/.test(draft.body) ||
         !lines[5].slice(14).trim() || /\[(authorization|tools|citations|egress|output|instruction)\]/.test(lines[5].slice(14)) ||
         ["authorization","tools","citations","egress","output"].some((key,i)=>!lines[i].startsWith("["+key+"] ") || lines[i]!==before[i])) throw Error();
      if(ticket===request.current) {
        preview(draft.body);
        report(file.name+" 与当前 v"+revision+" 的保护段和变量一致。请核对文件来源及以下指令。");
      }
    } catch {
      if(ticket===request.current) report("无法导入。请检查当前项目、父版本和胜出草稿，使用可信来源的完整导出文件。");
    }
  }
  return <details>
    <summary>导入实验草稿</summary>
    <p>选择本地 JSON 文件，最多 16 KB。载入只替换下方模板并清空变量值，不会提交发布。</p>
    <Button onClick={()=>input.current?.click()}>选择草稿文件</Button>
    <input hidden ref={input} type="file" accept=".json" aria-label="实验草稿文件" onChange={e=>{
      const file=e.target.files?.[0];
      e.target.value="";
      if(file) void read(file);
    }}/>
    <p role="status">{message}</p>
    {body && <>
      <p className="draft-instruction">{body.split("\n")[5].slice(14)}</p>
      <Button onClick={()=>{select(body);preview("");report("已载入模板，请核对正文和变量。")}}>载入编辑模板</Button>
    </>}
  </details>;
}
