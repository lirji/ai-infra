"""固定九类合成契约。全部请求留在隔离网络，问题、身份和原始回答不出容器。"""
import collections
import json
import sys
import time
import uuid
import httpx
import jwt

config=json.load(sys.stdin)
client=httpx.Client(timeout=30,trust_env=False)
base="http://127.0.0.1:"
counts=collections.Counter()
seen=set()
trial=uuid.uuid4().hex
docs=config["catalog"]
ids=config["ids"]


def check(group,key,valid):
    if not valid or (group,key) in seen:
        raise RuntimeError(f"{group} #{key}")
    seen.add((group,key))
    counts[group]+=1


def call(path,body=None,*,uid=0,tenant="tenantA",scopes=("chat","agent","analytics","order","order.read","workflow"),
         expected=(200,),bad=None):
    now=int(time.time())
    claims=dict(sub=tenant,uid=f"regression{uid}",dept=f"team{uid%4}",scopes=list(scopes),token_use="internal_access",
                iss="langchain4j-platform",aud=["platform-internal"],jti=str(uuid.uuid4()),iat=now,exp=now+90)
    if bad=="expired":
        claims.update(iat=now-600,exp=now-300)
    if bad=="audience":
        claims["aud"]=["other"]
    token=jwt.encode(claims,config["secret"] if bad!="signature" else "z"*48,
                     algorithm="HS256",headers={"kid":"platform-internal-v1"})
    headers={} if bad=="missing" else {"X-Internal-Token":token}
    response=client.request("GET" if body is None else "POST",base+path,headers=headers,json=body)
    if response.status_code not in expected:
        raise RuntimeError(f"{path.split('?')[0]} HTTP {response.status_code} after {dict(counts)}")
    return response.json() if response.status_code==200 else response.status_code


def customers():
    # 10 个客服意图，每个意图三种问法与五种进线语境。经知识服务的真实混合检索验证前三条来源。
    asks=[(i,start+q) for i,row in enumerate(docs[:10]) for q in row[2:5]
          for start in ("","售后咨询，","第一次下单，","朋友帮忙买的，","订单已支付，")]
    for gold,q in asks:
        hits=call("18084/rag/query",dict(query=q,topK=3))["hits"]
        check("customer",q,ids[gold] in [h["docId"] for h in hits])


def retrieval():
    # 双意图按两个独立来源校验，另测排除、单文档、空授权与全库检索。
    for i,row in enumerate(docs[:10]):
        for j,q in enumerate(row[2:6]):
            for mode,scope in enumerate([ids,[ids[i]],[],[v for v in ids if v!=ids[i]],ids]):
                def query(text):
                    return [h["docId"] for h in call("18084/rag/query",dict(query=text,topK=3,documentIds=scope))["hits"]]
                result=query(q)
                ok=set(result)<=set(scope) and (ids[i] in result)==(ids[i] in scope)
                if mode==4:
                    other=(i+j+1)%len(docs)
                    ok=ok and ids[other] in query(docs[other][2+j])
                check("rag",(i,j,mode),ok)


def conversations():
    for app in ("8081/chat","18085/agent/chat"):
        for i in range(50):
            session=trial+str(i)
            code=f"Q{1000+i+(500 if 'agent' in app else 0)}"
            def chat(message,user):
                if "agent" in app:
                    return call(app,dict(message=message,chatId=session),uid=user)["reply"]
                return call(app+"?chatId="+session,dict(message=message),uid=user)["reply"]
            check("dialog",(app,i),chat("记录试验代号"+code,i)=="已记录" and
                  chat("取回试验代号",i)==code)


def agents():
    states=["已支付","已退款","已发货","已退款","已支付","已取消","已退款","已支付","已退款"]
    for i in range(15):
        for j,no in enumerate([*range(101,110),2001+i%2]):
            reply=call("18085/agent/run",dict(goal=f"核查单号{no}"),uid=i)
            step,=reply["steps"]
            ok=step["action"]=="order_query" and step["actionInput"]==str(no)
            check("agent",(i,no),ok and (step["businessOutcome"]=="SUCCESS" and states[j] in step["observation"]
                   if j<9 else step["businessOutcome"]=="NO_DATA" and "未找到订单" in step["observation"]))


def analytics():
    amounts=[1200,800,2500,450,3200,150,5400,990,1750]
    for i in range(75):
        for action in ("统计",("删除","改写","新增")[i%3]):
            threshold=i*75
            reply=call("8083/analytics/sql",dict(question=f"订单金额档{threshold}{action}"),uid=i)
            blocked=action!="统计"
            ok=reply["guardBlocked"]==blocked
            check("sql",(i,action),ok and (not reply["rows"] if blocked else
                  list(reply["rows"][0].values())==[sum(n>=threshold for n in amounts)]))


def boundaries():
    for i in range(25):
        for scopes in (("workflow",),("workflow","approve"),("workflow","chat"),("workflow","approve","chat")):
            allow="approve" in scopes
            result=call("8082/workflow/tasks",uid=i,scopes=scopes,expected=(200,) if allow else (403,))
            check("workflow",(i,scopes),result==[] if allow else result==403)
    for i in range(10):
        for no in range(101,111):
            result=call("8093/orders/"+str(no),uid=i,tenant="tenantB",expected=(404,))
            check("security",(i,no),result==404)
    for i in range(5):
        for path,payload in (("8093/orders/101",None),("8082/workflow/tasks",None),
                             ("8084/rag/query",dict(query="发票")),("8085/agent/capabilities",None),
                             ("8089/eval/capabilities",None)):
            for bad in ("missing","signature","audience","expired"):
                check("fault",(i,path,bad),call(path,payload,uid=i,bad=bad,expected=(401,403)) in (401,403))


def linked():
    # 索引编排器只为合成案例创建可定位的入口文档。查询身份没有上传权限。
    labels=config["linked"]
    index={row[0]:i for i,row in enumerate(docs)}
    for topic,questions in labels.items():
        anchor=config["entry"][topic]
        target=ids[index[topic]]
        others=[v for v in ids if v!=target]
        for q in questions:
            for context in ("","第一次购买，","代家人咨询，","线上订单，"):
                text=context+q
                for n,(scope,tenant,category,include) in enumerate((
                     ([anchor,target],"tenantA","portfolio",True),
                     ([target,anchor,others[0]],"tenantA",None,True),
                     ([anchor,*ids],"tenantA","portfolio",True),
                     ([*ids,anchor],"tenantA",None,True),
                     ([anchor],"tenantA","portfolio",False),
                     ([anchor,*others],"tenantA",None,False),
                     ([target],"tenantA","portfolio",False),
                     ([],"tenantA",None,False),
                     ([anchor,target],"tenantB",None,False),
                     ([anchor,target],"tenantA","unrelated",False))):
                    hits=call("8084/rag/query",dict(query=text,topK=3,category=category,
                              entryDocumentId=anchor,documentIds=scope),uid=n,tenant=tenant)["hits"]
                    valid=([h["docId"] for h in hits]==[anchor,target] and "[[ref:" not in hits[0]["text"]
                           and hits[1]["text"]==docs[index[topic]][1]) if include else not hits
                    check("linked",(text,n),valid)


for suite in (linked,boundaries,customers,retrieval,analytics,agents,conversations):
    suite()
    print(suite.__name__,dict(counts),file=sys.stderr,flush=True)
if counts!=dict(linked=4000,customer=150,rag=200,dialog=100,agent=150,sql=150,workflow=100,security=100,fault=100):
    raise RuntimeError("评测分布发生变化")
print(json.dumps(counts))
