"""按题库、模型、请求及账本交叉核验，发布不含输入和密钥的离线报告。"""
from billing import query
from pathlib import Path
import argparse,json,sys,uuid,math
from collections import defaultdict
from decimal import Decimal
sys.path.insert(0,"tests")
from scale_eval import frozen,packs,VERSION

def build(folder,field_digest=None):
    packer=packs
    sources=folder
    if field_digest:
        import hashlib
        from field_eval import packs as packer
        raw=(folder/"cases.json").read_text()
        digest=hashlib.sha256(raw.encode()).hexdigest()
        if digest!=field_digest or not folder.name.startswith("field-"):raise ValueError("独立题库指纹不符")
        sources=folder/"packs"
    else:
        raw,digest=frozen()
        if digest!=VERSION:raise ValueError("题库已改变")
    rows=json.loads(raw)
    if len(rows)!=10000 or rows[9000:]!=json.loads(frozen()[0])[9000:]:raise ValueError("语义对照集有变化")
    expected={(tuple(ids),m):group for group,ids,_ in packer(rows) for m in ("gpt-4.1","gpt-4.1-mini")}
    if field_digest:
        hashes={tuple(ids):hashlib.sha256(json.dumps(msg,ensure_ascii=False).encode()).hexdigest() for _,ids,msg in packer(rows)}
    files=[json.loads(f.read_text()) for f in sources.glob("*.json")]
    ids={str(uuid.UUID(x["rid"])) for x in files}
    if len(ids)!=len(expected) or len(files)!=len(ids):raise ValueError("请求缺失或重复")
    ledger=json.loads(query("db","select json_agg(u) from (select id,model,outcome,duration_ms,estimated_usd::text usd from usage_estimate where project=1 and provider='openai' and id::text in ('"+"','".join(sorted(ids))+"'))u;"))
    index={x["id"]:x for x in ledger}
    if set(index)!=ids or len(ledger)!=len(ids):raise ValueError("未找到一一对应的 OpenAI 账本记录")
    scores=defaultdict(list)
    for x in files:
        # 首轮复用的 800 包早于请求指纹功能。只为这次冻结的非长文本包兼容缺失值。
        legacy=(folder.name=="field-7883ef6218374a3cad9b0514004d6be4" and x["group"]!="长上下文" and "input_sha256" not in x)
        if field_digest and not legacy and x.get("input_sha256")!=hashes[tuple(x["ids"])]:raise ValueError("输入结构有变化")
        u=index[x["rid"]]
        group=expected.pop((tuple(x["ids"]),x["model"]))
        if (group,x["model"],x["digest"])!=(x["group"],u["model"],digest) or (u["outcome"]=="SUCCEEDED")==("error" in x):raise ValueError("账本不符")
        if u["outcome"] not in ("SUCCEEDED","FAILED"):raise ValueError("请求终态未确定")
        valid=x.get("valid",False)
        if type(valid)!=bool or ("error" in x and valid) or ("error" not in x and "valid" not in x):
            raise ValueError("包状态与终态不符")
        if valid and (len(x["values"])!=20 or any(type(v)!=int for v in x["values"])):raise ValueError("格式错误")
        u["score"]=sum(valid and rows[i]["answer"]==x["values"][j] for j,i in enumerate(x["ids"]))
        if "error" not in x and (x.get("correct")!=u["score"] or (not valid and x.get("values")!=[])):
            raise ValueError("原始题包与重新评分不符")
        u["invalid"]=not valid and "error" not in x
        scores[group,x["model"]].append(u)
    report=[]
    for (category,model),group in sorted(scores.items()):
        durations=sorted(x["duration_ms"] for x in group)
        report.append(dict(category=category,model=model,total=len(group)*20,correct=sum(x["score"] for x in group),
          invalid=20*sum(x["invalid"] for x in group),failed=20*sum(x["outcome"]!="SUCCEEDED" for x in group),
          priced=sum(x["usd"]!=None for x in group),p95=durations[math.ceil(len(group)*.95)-1],
          usd=float(sum(Decimal(x["usd"] or "0") for x in group))))
    cache=json.loads(Path(".local/vector-scale.json").read_text())
    if sorted(x["id"] for x in cache)!=list(range(9000,10000)):raise ValueError("缓存题缺失")
    for x in cache:
        expected=bool(rows[x["id"]]["answer"])
        if (type(x["accepted"])!=bool or x["correct"] is not (x["accepted"]==expected)
            or not -1.000001<=x["sim"]<=1.000001 or not 0.5<=x["cutoff"]<=1
            or x["accepted"] and x["sim"]<x["cutoff"]):
            raise ValueError("缓存判定与原始样本不符")
    return dict(run=str(uuid.UUID(folder.name.removeprefix("scale-").removeprefix("field-"))),digest=digest,rows=report,
      cache=dict(hits=sum(x["accepted"] and rows[x["id"]]["answer"]==1 for x in cache),
                 falseHits=sum(x["accepted"] and rows[x["id"]]["answer"]==0 for x in cache),total=len(cache)))
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--verify",action="store_true",help="只核对账本、已发布报告和仓库结果")
    parser.add_argument("--field-digest")
    args=parser.parse_args()
    report=build(args.folder,args.field_digest)
    prefix="field-" if args.field_digest else "scale-"
    if args.field_digest:report["suite"]="field"
    approved_digest=report["digest"]
    if args.verify:
        saved=query("db",f"""select report::text from scale_result where project=1 and run='{report["run"]}' and digest='{approved_digest}';""")
        frozen_report=Path("docs/results/"+prefix+report["run"]+".json")
        if not saved or json.loads(saved)!=report or json.loads(frozen_report.read_text())!=report:
            raise ValueError("重新评分、已发布内容或仓库报告不一致")
        print("900 requests verified against OpenAI usage, project report and frozen result")
        raise SystemExit(0)
    raw=json.dumps(report,ensure_ascii=False,indent=2)+"\n"
    result=query("db",f"""insert into scale_result(project,run,digest,report) values(1,'{report["run"]}','{approved_digest}',convert_from(decode('{raw.encode().hex()}','hex'),'UTF8')::jsonb)
    on conflict(project,run) do update set digest=excluded.digest where scale_result.report=excluded.report returning run;""")
    if result!=report["run"]:raise ValueError("同批次结果冲突")
    Path("docs/results").mkdir(exist_ok=True)
    Path("docs/results/"+prefix+result+".json").write_text(raw)
    for model in sorted(set(r["model"] for r in report["rows"])):
        print(model,{k:sum(r[k] for r in report["rows"] if r["model"]==model) for k in ("correct","invalid","failed","priced","usd")})
