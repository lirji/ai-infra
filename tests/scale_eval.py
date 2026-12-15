"""版本化万题集。业务输入仅含合成数值，按题型分组，不将答案写入请求。"""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json, hashlib, uuid, urllib.request, random, time, math, sqlite3
from corpus import cases as original

def cases():
    rows=[]
    def add(topic,question,answer):
        rows.append(dict(group=topic,prompt=question,answer=int(answer)))
    rng=random.Random(20261215)
    with sqlite3.connect(":memory:") as db:
        for i in range(250):
            a=i+31
            b=2+i%13
            c=rng.randint(3,29)
            for q,v in [
              (f"Integer.bitCount({a})",a.bit_count()),(f"Math.floorDiv(-{a},{b})",-a//b),
              (f"Integer.numberOfTrailingZeros({a})",(a & -a).bit_length()-1),
              (f"IntStream.range({b},{a}).sum()",sum(range(b,a))),
              (f"({a} << 2) ^ {b}",a*4^b),(f"new int[{a}][{b}].length",a)]:
                add("Java",f"Java 表达式 {q} 求值",v)
            table=f"(VALUES ({a}),({b}),({a}),({c}),(NULL))"
            for expr in ["COUNT(DISTINCT n)","SUM(n)","COUNT(*)-COUNT(n)",f"SUM(CASE WHEN n>{b} THEN 1 ELSE 0 END)","COUNT(DISTINCT COALESCE(n,0))",f"SUM(COALESCE(n,{c}))"]:
                sql=f"WITH t(n) AS {table} SELECT {expr} FROM t"
                add("SQL",sql,db.execute(sql).fetchone()[0])
            for q,v in [(f"Raft 共{a}个节点，最多容忍多少个失联仍可选主",a-(a//2+1)),(f"Kafka {a}个分区和{b}个消费者，均分后最大分区数",(a+b-1)//b),
                        (f"{a}条消息每条{c}字节，{b}份副本共占多少字节",a*b*c),(f"分布式限流每秒{a}次，{b}秒内匀速满载总数",a*b)]:
                add("分布式",q,v)
            for q,v in [(f"求 {a} 与 {b} 的最大公约数",math.gcd(a,b)),(f"从{a}人选两人有几种无序组合",math.comb(a,2)),(f"{b}×x+{c}={a*b+c} 求 x",a),(f"1到{a}中有多少个{b}的倍数",a//b)]:
                add("数学逻辑",q,v)
            for j in range(4):
                order=50000+i*4+j
                amount=a*(j+2)
                add("信息提取",f"从订单{order} 金额{amount} 数量{b} 仓位{c}中提取"+["订单号","金额","数量","仓位"][j],[order,amount,b,c][j])
                add("业务场景",[
                    f"订单{order}有{a}件，单价{b}元，优惠{c}元，应付多少元",
                    f"仓库{order}期初{a}件，退回{b}件又发货{c}件，余量",
                    f"工单{order}已处理{b}件，计划共{a}件，尚余多少件",
                    f"车次{order}运送{a}箱，每车装{c}箱，至少几车"][j],[a*b-c,a+b-c,a-b,(a+c-1)//c][j])
                add("多轮",[f"编号{order}初值{a}",[f"增加{b}后减去{c}",f"减去{b}后翻倍",f"扩大{b}倍后增加{c}",f"增加{c}后取与{b}相除的余数"][j]],[a+b-c,(a-b)*2,a*b+c,(a+c)%b][j])
                add("长上下文",f"查找编号{order}对应的金额",amount)
    rows.extend(dict(group="语义缓存",prompt=x["prompt"],answer=int(x["answer"])) for x in original()[1200:])
    for i in range(250):
        topic="归档"+("甲乙丙丁戊己庚辛壬癸"[i//25])+("一二三四五六七八九十甲乙丙丁戊己庚辛壬癸东西南北中"[i%25])
        q="什么是"+topic+"？"
        for q2,val in [(topic+"是什么？",1),("如何配置"+topic+"？",0)]:
            add("语义缓存",[q,q2],val)
    assert len(rows)==len({str(r["prompt"]) for r in rows})==10000
    return rows

def frozen():
    text=json.dumps(cases(),ensure_ascii=False,separators=(",",":"))
    return text,hashlib.sha256(text.encode()).hexdigest()

def packs(rows):
    rng=random.Random(42)
    for group in dict.fromkeys(r["group"] for r in rows[:9000]):
        ids=[i for i,r in enumerate(rows) if r["group"]==group]
        rng.shuffle(ids)
        for offset in range(0,len(ids),20):
            batch=ids[offset:offset+20]
            prompts=[rows[i]["prompt"] for i in batch]
            msg=[dict(role="system",content="逐题独立求解。仅输出一个有20个十进制整数的JSON数组，按题号顺序，不解释。")]
            if group=="多轮":
                msg.extend([dict(role="user",content="按顺序记住20个初值：\n"+"\n".join(x[0] for x in prompts)),dict(role="assistant",content="已记录。")])
                prompts=[x[1]+"后结果" for x in prompts]
            if group=="长上下文":
                lines=[f"编号{50000+i} 金额{(i//4+31)*(i%4+2)}" for i in ids_for_context(prompts,rng)]
                msg.append(dict(role="user",content="以下为待查记录表：\n"+"\n".join(lines)))
            msg.append(dict(role="user",content="\n".join(f"{j+1}. {x}" for j,x in enumerate(prompts))))
            assert sum(len(m['content'].encode()) for m in msg)<=16384
            yield group,batch,msg

def ids_for_context(prompts,rng):
    wanted={int(q[4:9])-50000 for q in prompts}
    assert len(wanted)==20 and all(0<=i<1000 for i in wanted)
    ids=list(wanted)+rng.sample(sorted(set(range(1000))-wanted),580-len(wanted))
    rng.shuffle(ids)
    return ids

if __name__=="__main__":
    raw,digest=frozen()
    rows=json.loads(raw)
    jobs=list(packs(rows))
    print(digest,len(jobs),max(sum(len(m['content'].encode()) for m in j[2]) for j in jobs))
    Path(".local/scale.json").write_text(raw)

VERSION="dfa9625ee6b25b848ccda07a8c4a1796eccebd17e4975166a65959e290cab2b5"

def evaluate(api,mini,full):
    raw,digest=frozen()
    assert digest==VERSION
    rows=json.loads(raw)
    return execute(api,mini,full,rows,digest,packs,Path(".local")/("scale-"+uuid.uuid4().hex))

def execute(api,mini,full,rows,digest,packs,folder):
    folder.mkdir(mode=0o700)
    print(folder,flush=True)
    version=api()["policy"]["version"]
    from check import wait
    wait(lambda:len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=version])==2)
    def one(job):
        group,ids,messages,model,item=job
        path=folder/f"{ids[0]}-{model}.json"
        d=dict(group=group,ids=ids,model=model,digest=digest,input_sha256=hashlib.sha256(json.dumps(messages,ensure_ascii=False).encode()).hexdigest())
        body=dict(model="nexus-chat",max_tokens=384,messages=messages)
        req=urllib.request.Request("http://127.0.0.1:19120/v1/chat/completions",json.dumps(body,ensure_ascii=False).encode(),{"Authorization":"Bearer "+item["secret"],"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(req,timeout=38) as r:
                d["rid"]=r.headers["X-Request-Id"]
                choice=json.load(r)["choices"][0]
            try: values=json.loads(choice["message"]["content"])
            except ValueError:values=None
            ok=choice["finish_reason"]=="stop" and type(values)==list and len(values)==20 and all(type(v)==int for v in values)
            d.update(valid=ok,values=values if ok else [],correct=sum(ok and values[j]==rows[i]["answer"] for j,i in enumerate(ids)))
        except (OSError,TimeoutError) as e:
            d["error"]=str(getattr(e,"code","timeout"))
            if hasattr(e,"headers"):d["rid"]=e.headers.get("X-Request-Id")
        path.write_text(json.dumps(d,ensure_ascii=False))
        return d
    jobs=[(*p,m,k) for p in packs(rows) for m,k in (("gpt-4.1",full),("gpt-4.1-mini",mini))]
    with ThreadPoolExecutor(7) as pool:
        for i in range(0,len(jobs),28):
            block=list(pool.map(one,jobs[i:i+28]))
            errors=sum("error" in r for r in block)
            print(i+len(block),block[-1]["group"],errors,"errors",sum(r.get("valid",False) for r in block),"valid",flush=True)
            if errors>=4:raise RuntimeError("出站失败，停止后续调用并核对账本")
