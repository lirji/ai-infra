"""按题库、模型、请求及账本交叉核验，发布不含输入和密钥的离线报告。"""
from billing import query
from pathlib import Path
import json,sys,uuid,math
from collections import defaultdict
from decimal import Decimal
sys.path.insert(0,"tests")
from scale_eval import frozen,packs,VERSION

def build(folder):
    raw,digest=frozen()
    if digest!=VERSION:raise ValueError("题库已改变")
    rows=json.loads(raw)
    expected={(tuple(ids),m):group for group,ids,_ in packs(rows) for m in ("gpt-4.1","gpt-4.1-mini")}
    files=[json.loads(f.read_text()) for f in folder.glob("*.json")]
    ids={str(uuid.UUID(x["rid"])) for x in files}
    if len(ids)!=len(expected) or len(files)!=len(ids):raise ValueError("请求缺失或重复")
    ledger=json.loads(query("db","select json_agg(u) from (select id,model,outcome,duration_ms,estimated_usd::text usd from usage_estimate where project=1 and id::text in ('"+"','".join(sorted(ids))+"'))u;"))
    index={x["id"]:x for x in ledger}
    scores=defaultdict(list)
    for x in files:
        u=index[x["rid"]]
        group=expected.pop((tuple(x["ids"]),x["model"]))
        if (group,x["model"],x["digest"])!=(x["group"],u["model"],VERSION) or (u["outcome"]=="SUCCEEDED")==("error" in x):raise ValueError("账本不符")
        valid=x.get("valid",False)
        if valid and (len(x["values"])!=20 or any(type(v)!=int for v in x["values"])):raise ValueError("格式错误")
        u["score"]=sum(valid and rows[i]["answer"]==x["values"][j] for j,i in enumerate(x["ids"]))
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
    return dict(run=str(uuid.UUID(folder.name.removeprefix("scale-"))),digest=digest,rows=report,
      cache=dict(hits=sum(x["accepted"] and rows[x["id"]]["answer"]==1 for x in cache),
                 falseHits=sum(x["accepted"] and rows[x["id"]]["answer"]==0 for x in cache),total=len(cache)))
if __name__=="__main__":
    report=build(Path(sys.argv[1]))
    raw=json.dumps(report,ensure_ascii=False,indent=2)+"\n"
    result=query("db",f"""insert into scale_result(project,run,digest,report) values(1,'{report["run"]}','{VERSION}',convert_from(decode('{raw.encode().hex()}','hex'),'UTF8')::jsonb)
    on conflict(project,run) do update set digest=excluded.digest where scale_result.report=excluded.report returning run;""")
    if result!=report["run"]:raise ValueError("同批次结果冲突")
    Path("docs/results").mkdir(exist_ok=True)
    Path("docs/results/scale-"+result+".json").write_text(raw)
    for model in sorted(set(r["model"] for r in report["rows"])):
        print(model,{k:sum(r[k] for r in report["rows"] if r["model"]==model) for k in ("correct","invalid","failed","priced","usd")})
