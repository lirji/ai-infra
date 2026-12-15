"""按题组发送同一份盲测，账本确认后保存匿名结果。失败不自动补发。"""
import concurrent.futures as cf
import hashlib,json,os,re,time,urllib.request,uuid
from pathlib import Path
from corpus import cases,freeze
from check import gateway,wait

VERSION="76bee1d96e719b8c9dea0edc7932cb21eb08b1b7678ade86ebb6b8ef5db56706"
SYSTEM="逐行解题，按输入顺序仅返回一个 JSON 整数数组，每题一个整数，保留负号。不要解释或附加格式。"
def packs():
    rows=cases()
    assert freeze()[1]==VERSION
    for group in dict.fromkeys(x["group"] for x in rows[:1200]):
        data=[(i,x) for i,x in enumerate(rows) if x["group"]==group]
        for i in range(0,len(data),10):
            pack=data[i:i+10]
            prompt=[x["prompt"] for _,x in pack]
            messages=[dict(role="system",content=SYSTEM)]
            if group=="多轮":
                messages += [dict(role="user",content="按行记住各仓库初始库存：\n"+"\n".join(x.split("。")[0] for x in prompt)),dict(role="assistant",content="已按顺序记录。")]
                prompt=[x.split("。")[1]+"还剩几件？" for x in prompt]
            messages.append(dict(role="user",content="\n".join(f"{n+1}. {q}" for n,q in enumerate(prompt))))
            yield group,pack,messages

def evaluate(api,mini,full):
    out=Path(".local")/("suite-"+uuid.uuid4().hex)
    out.mkdir(mode=0o700)
    print(out,flush=True)
    def one(job):
        group,pack,msg,model,item=job
        row=dict(group=group,model=model,ids=[i for i,_ in pack],version=VERSION)
        target=out/f"{row['ids'][0]:04}-{model}.json"
        payload=dict(model="nexus-chat",messages=msg,max_tokens=256)
        req=urllib.request.Request(gateway+"chat/completions",json.dumps(payload).encode(),{"Authorization":"Bearer "+item["secret"],"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(req,timeout=36) as res:
                row["rid"]=res.headers["X-Request-Id"]
                c=json.load(res)["choices"][0]
            text=c["message"]["content"].strip()
            try:values=json.loads(text)
            except ValueError:values=None
            valid=c["finish_reason"]=="stop" and isinstance(values,list) and len(values)==len(pack) and all(type(x) is int for x in values)
            row.update(valid=valid,scores=[bool(valid and str(values[i])==x["answer"]) for i,(_,x) in enumerate(pack)])
        except (urllib.error.URLError,TimeoutError) as e:
            row.update(error=str(getattr(e,"code","timeout")),rid=e.headers.get("X-Request-Id") if hasattr(e,"headers") else None)
        target.write_text(json.dumps(row,ensure_ascii=False))
        return row
    jobs=[(*p,m,k) for p in packs() for m,k in [("gpt-4.1-mini",mini),("gpt-4.1",full)]]
    with cf.ThreadPoolExecutor(4) as pool:
        for i in range(0,len(jobs),12):
            rows=list(pool.map(one,jobs[i:i+12]))
            print(i+len(rows),"packs",sum("error" in r for r in rows),"failed in block",flush=True)
            if sum("error" in r for r in rows)>=4:raise RuntimeError("错误率过高，停止新请求")
    print("finished",out)
