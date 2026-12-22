"""在知识服务里生成只读候选文档集。先测真实召回、重排和越权，再替换一个快照指针。"""
import hashlib
import json
import math
from pathlib import Path
import sys
import time
import uuid
import httpx
import jwt

config=json.load(sys.stdin)
catalog=config["catalog"]
action=config["action"]
snapshot=Path("/tmp/index.json")
state=json.loads(snapshot.read_text()) if snapshot.exists() else {}
current=state.get("active")
digest=hashlib.sha256(json.dumps(catalog,sort_keys=True).encode()).hexdigest()
client=httpx.Client(timeout=30,trust_env=False)
base="http://127.0.0.1:"
elapsed=[]


def require(value,reason):
    if not value:
        raise RuntimeError(reason)


def call(path,data,tenant="tenantA",status=200):
    now=int(time.time())
    token=jwt.encode(dict(sub=tenant,uid="synthetic",scopes=["chat","ingest"],token_use="internal_access",
                         iss="langchain4j-platform",aud=["platform-internal"],jti=str(uuid.uuid4()),iat=now,exp=now+90),
                     config["secret"],algorithm="HS256",headers={"kid":"platform-internal-v1"})
    start=time.monotonic()
    response=client.post(base+path,headers={"X-Internal-Token":token},json=data)
    elapsed.append(round((time.monotonic()-start)*1000))
    require(response.status_code==status,f"{path} HTTP {response.status_code}")
    return response.json() if status==200 else None


def measure():
    return client.get(base+"19109/metrics").raise_for_status().json()


def task(model,project,path,**params):
    response=client.post(config["gateway"]+"/"+path,headers={"Authorization":"Bearer test-"+model,
                         "X-Expected-Project":str(project),"Idempotency-Key":str(uuid.uuid4())},
                         json=dict(model=model,**params))
    require(response.status_code==200 and response.headers.get("X-Request-Id"),f"{path} HTTP {response.status_code}")
    return response.json()


def rank_quality(questions):
    """对相同的全部文档分别计算向量相似度和交叉编码器分数。"""
    docs=[r[1] for r in catalog]
    corpus=docs+[q for _,q in questions]
    vectors=[]
    for start in range(0,len(corpus),64):
        batch=corpus[start:start+64]
        rows=task("embedding-default",2,"embeddings",input=batch,dimensions=512)["data"]
        require([r["index"] for r in rows]==list(range(len(batch))),"批次内向量位置不符")
        vectors.extend(r["embedding"] for r in rows)
    require(len(vectors)==len(docs)+len(questions) and all(len(v)==512 for v in vectors),"向量响应不完整")
    coarse=[]
    reranked=[]
    for (gold,question),q in zip(questions,vectors[len(docs):]):
        scores=[sum(a*b for a,b in zip(q,v)) for v in vectors[:len(docs)]]
        coarse.append(sorted(range(len(docs)),key=scores.__getitem__,reverse=True).index(gold)+1)
        result=task("rerank-default",3,"rerank",query=question,documents=docs,top_n=len(docs))["results"]
        order=[r["index"] for r in result]
        require(sorted(order)==list(range(len(docs))),"重排漏项")
        reranked.append(order.index(gold)+1)
    return quality(coarse),quality(reranked)


def quality(ranks):
    return dict(mrr=round(sum(1/x for x in ranks)/len(ranks),5),
                recall3=sum(x<=3 for x in ranks)/len(ranks),cases=len(ranks))


def publish(data):
    temp=snapshot.with_suffix(".new")
    temp.write_text(json.dumps(data))
    temp.replace(snapshot)


require(12<=len(catalog)<=128 and all(len(row)>=6 for row in catalog) and len({row[0] for row in catalog})==len(catalog),"索引清单不完整")
if action=="rollback":
    candidate=state.get("previous")
    require(candidate,"没有可回退索引")
    catalog=candidate["catalog"]
elif action=="rebuild" or not current or current["digest"]!=digest and state.get("blocked")!=digest:
    version="kb"+uuid.uuid4().hex[:12]
    ids=[]
    for name,text,*_ in catalog:
        # 标题分代，禁止候选入库覆盖现役文档。
        doc=call("8084/rag/documents",dict(title=version+"-"+name+".md",text=text,category=version))
        require(doc["tenantId"]=="tenantA" and doc["segmentCount"]==1,"文档不可用")
        ids.append(doc["docId"])
    candidate=dict(ids=ids,digest=digest,category=version,catalog=catalog)
else:
    candidate=current
    catalog=candidate["catalog"]

ids=candidate["ids"]
require(len(set(ids))==len(catalog),"重复文档")
questions=[(i,q) for i,row in enumerate(catalog) for q in row[2:]]
before=measure()
ranks=[]
for i,q in questions:
    result=call("8084/rag/query",dict(query=q,category=candidate["category"],documentIds=ids,topK=5))
    hits=result["hits"]
    require(hits and all(h["docId"] in ids and h["category"]==candidate["category"] for h in hits),"跨版本或零命中")
    order=[h["docId"] for h in hits]
    ranks.append(order.index(ids[i])+1 if ids[i] in order else math.inf)
after=measure()
work={k:after[k]-before[k] for k in after}
require(work["embeddings"]>=len(questions) and 0<work["reranks"]<len(questions),f"检索策略未生效 {work}")
for i,row in enumerate(catalog):
    q=row[2]
    hidden=call("8084/rag/query",dict(query=q,documentIds=[]))
    require(not hidden["hits"],"空授权集合泄漏")
    scoped=call("8084/rag/query",dict(query=q,documentIds=[ids[i]],category=candidate["category"]))
    require([h["docId"] for h in scoped["hits"]]==[ids[i]],"文档范围不符")
    denied=client.post(base+"8084/rag/query",json=dict(query=q))
    require(denied.status_code in (401,403),"匿名读取未拦截")
vector,ranker=rank_quality(questions)
metrics=quality(ranks)
require(metrics["recall3"]>=.95 and metrics["mrr"]>=.9,f"候选质量不足 {metrics}")
if action!="rollback" and current and candidate!=current:
    require(metrics["mrr"]>=current["metrics"]["mrr"] and metrics["recall3"]>=current["metrics"]["recall3"],"索引质量退化")
if candidate!=current:
    candidate["metrics"]=metrics
    publish(dict(active=candidate,previous=current,blocked=current["digest"] if action=="rollback" else None))
try:
    checked=call("18084/rag/query",dict(query=catalog[0][2],topK=3))
    require(checked["hits"][0]["docId"]==ids[0],"路由验证失败")
    answer=call("8081/chat?chatId="+uuid.uuid4().hex,dict(message="测试店退款时限几天？"))
    require(answer["reply"]=="7天","会话未使用知识库")
except Exception:
    if candidate!=current:
        if current:publish(state)
        else:snapshot.unlink()
    raise
print(json.dumps(dict(version=candidate["category"],quality=metrics,vector=vector,ranker=ranker,work=work,
        cases=3*len(questions)+3*len(ids)+2,p95Ms=sorted(elapsed)[math.ceil(len(elapsed)*.95)-1])))
