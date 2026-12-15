"""固定模型与自动路由使用相同盲测题。只发送公开合成问题，不保存回答和密钥。"""
import json, math, re, time, urllib.request
from decimal import Decimal
from pathlib import Path
from check import gateway,wait

# 正确答案只在客户端使用。题目独立请求，避免整卷格式错误污染其它题。
CASES=[
 ("单位","一字节等于多少位？",8),
 ("时间","90 分钟是多少秒？",5400),
 ("进制","十六进制 FF 的十进制值？",255),
 ("协议","HTTP 请求过多的状态码？",429),
 ("容量","1 MiB 包含多少字节？",1048576),
 ("集合","四元素集合共有多少个子集？",16),
 ("吞吐","分析一台单线程服务器，每项严格耗时 25 毫秒，无额外开销，每秒最多完成几项？",40),
 ("计数","分析代码：Python 的 sum(range(3,20,4)) 返回多少？",55),
 ("仲裁","推导 9 节点严格多数派最少需要几票？",5),
 ("重试","分析初始一次、随后最多重试三次，前两次失败第三次成功，共发送几次？",3),
 ("调度","分析任务 A、B、C 分别耗时 2、3、7 秒，A 与 B 并行结束后执行 C，最快几秒？",10),
 ("组合","推导 7 个节点中任选两个建立无向连接，共有多少种选法？",21),
]

def evaluate(api,mini,full):
    rows=[]
    path=Path(".local")/("quality-"+str(time.time_ns())+".json")
    for i,(topic,text,answer) in enumerate(CASES):
        variants=[("mini",mini),("full",full),("auto",full)]
        for strategy,item in variants[i%3:]+variants[:i%3]:
            headers={"Authorization":"Bearer "+item["secret"],"Content-Type":"application/json"}
            if strategy=="auto":headers["X-Nexus-Route"]="auto"
            payload=dict(model="nexus-chat",max_tokens=64,messages=[dict(role="user",content=text+"只输出十进制整数，不带标点、单位或解释。")])
            req=urllib.request.Request(gateway+"chat/completions",json.dumps(payload).encode(),headers)
            try:
                with urllib.request.urlopen(req,timeout=35) as resp:
                    rid=resp.headers["X-Request-Id"]
                    reason=resp.headers.get("X-Route-Reason","fixed")
                    choice=json.load(resp)["choices"][0]
                wait(lambda:api("?trace="+rid)["usage"])
                u=api("?trace="+rid)["usage"][0]
                assert u["provider"]=="openai" and u["outcome"]=="SUCCEEDED" and u["estimated_usd"] is not None
                if strategy!="auto":assert u["model"]==("gpt-4.1" if strategy=="full" else "gpt-4.1-mini")
                value=choice["message"]["content"].strip()
                valid=choice["finish_reason"]=="stop" and bool(re.fullmatch("[0-9]+",value))
                rows.append(dict(topic=topic,strategy=strategy,model=u["model"],reason=reason,valid=valid,
                    correct=valid and int(value)==answer,ms=u["duration_ms"],usd=str(u["estimated_usd"])))
            except (urllib.error.URLError,TimeoutError) as error:
                rows.append(dict(topic=topic,strategy=strategy,correct=False,valid=False,error=getattr(error,"code","timeout")))
            path.write_text(json.dumps(rows,ensure_ascii=False,indent=2))
        print("completed",i+1,flush=True)
    for name in ("mini","full","auto"):
        group=[r for r in rows if r["strategy"]==name]
        score=sum(x["correct"] for x in group)
        completed=[r for r in group if "error" not in r]
        cost=sum(Decimal(x["usd"]) for x in completed)
        print(name,"correct",score,"transport_failures",len(group)-len(completed),"invalid",sum(not x["valid"] for x in completed),
              "known_usd",cost,"per_correct",cost/score if score and len(completed)==len(group) else None,
              "p95_ms",sorted(x["ms"] for x in completed)[math.ceil(.95*len(completed))-1] if completed else None)
    if any("error" in r for r in rows):raise RuntimeError("部分请求未完成，已保留逐项结果，禁止自动补发")
