import {DraftImport} from "./DraftImport";
import { useState } from "react";
import { Button, Input } from "antd";

// 变量只在本地展开一次。仅把用户确认后的结果送到原有版本表单。
export function PromptDraft({apply,base,revision,parent}:{base:string;revision:number;parent:string;apply:(body:string)=>void}) {
  const [text, edit] = useState("");
  const [values, fill] = useState<Map<string,string>>(() => new Map());
  const pattern = /\{\{([A-Za-z_][A-Za-z0-9_]{0,39})\}\}/g;
  const names = [...new Set(Array.from(text.matchAll(pattern), match => match[1]))];
  const output = text.replace(pattern, (_, name) => values.get(name) || "");
  const valid = text.trim().length > 0 && names.length <= 12 && names.every(name=>values.get(name)?.trim())
    && !/\{\{|\}\}/.test(output) && output.length <= 1200;
  return <details className="prompt-draft">
    <summary>用变量生成草稿</summary>
    <p>最多 12 个变量，使用英文名。请勿填写凭据。仅展开一次，应用后请检查下方发布正文。</p>
    {revision>0 && <DraftImport base={base} revision={revision} parent={parent} select={body=>{edit(body);fill(new Map())}}/>}
    <Input.TextArea aria-label="模板正文" rows={3} maxLength={1200} value={text}
      placeholder="你是 {{team}} 的助手，请用 {{language}} 回答。"
      onChange={e=>edit(e.target.value)} />
    {names.slice(0,12).map(name=><label key={name}>{name}
      <Input value={values.get(name)||""} maxLength={256}
        onChange={e=>fill(new Map(values).set(name,e.target.value))}/>
    </label>)}
    <p className="draft-instruction">{valid?output:"填写完整的变量后可预览，正文上限 1200 字。"}</p>
    <Button disabled={!valid} onClick={()=>apply(output)}>应用到发布正文</Button>
  </details>;
}
