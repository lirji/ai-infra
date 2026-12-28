"""只读实际索引快照。两轮使用相同的授权范围、检索参数和问法，不计签发测试令牌所用时间。"""
import hashlib
import json
import math
from pathlib import Path
import sys
import time
import uuid
import httpx
import jwt

secret=sys.stdin.read()
state=Path("/tmp/index.json")
original=state.read_bytes()
active=json.loads(original)["active"]
ids=active["ids"]
client=httpx.Client(base_url="http://127.0.0.1:8084",trust_env=False,timeout=20)


def stats():
    return client.get("http://127.0.0.1:19109/metrics").raise_for_status().json()


def sweep():
    times=[]
    ranks=[]
    evidence=[]
    orders=[]
    samples=[]
    before=last=stats()
    for gold,row in zip(ids,active["catalog"],strict=True):
        for query in row[2:]:
            now=int(time.time())
            claims=dict(sub="tenantA",uid="synthetic",scopes=["chat"],token_use="internal_access",
                        iss="langchain4j-platform",aud=["platform-internal"],jti=str(uuid.uuid4()),iat=now,exp=now+90)
            token=jwt.encode(claims,secret,algorithm="HS256",headers={"kid":"platform-internal-v1"})
            start=time.monotonic()
            response=client.post("/rag/query",headers={"X-Internal-Token":token},
                json=dict(query=query,topK=5,documentIds=ids,category=active["category"]))
            times.append(1000*(time.monotonic()-start))
            matches=response.raise_for_status().json()["hits"]
            order=[item["docId"] for item in matches]
            if not order or not set(order)<=set(ids) or any(m["category"]!=active["category"] for m in matches):
                raise RuntimeError("无效检索范围")
            # 在计时区间外读取模型累积值。单独校验每道题，拒绝夹杂其他请求的测量。
            current=stats()
            work={k:v-last[k] for k,v in current.items()}
            last=current
            if work["embeddings"]!=1 or work["reranks"] not in (0,1):
                raise RuntimeError("单题模型请求次数异常")
            samples.append(dict(case=len(times),totalMs=round(times[-1],2),
                                embeddingMs=work["embeddingMs"],rerankMs=work["rerankMs"]))
            orders.append((evidence_order(matches,ids),work["reranks"]))
            evidence.append(evidence_rank(matches,dict(docId=gold,exact=row[1])))
            ranks.append(order.index(gold)+1 if gold in order else math.inf)
    delta={k:v-before[k] for k,v in last.items()}
    n=len(ranks)
    if delta["embeddings"]!=n or not delta["reranks"]:raise RuntimeError("未执行完整检索")
    def p95(values):
        return round(sorted(values)[math.ceil(.95*n)-1],2)
    return dict(cases=n,p95Ms=p95(times),maxMs=round(max(times),2),
                embeddingP95Ms=p95(x["embeddingMs"] for x in samples),
                rerankPairs=delta["rerankPairs"],reranks=delta["reranks"],
                slowest=sorted(samples,key=lambda sample:sample["totalMs"],reverse=True)[:3],
                requests=n+delta["reranks"],hits=delta["embeddingHits"]+delta["rerankHits"],
                evidenceMRR=round(sum(1/r for r in evidence)/n,5),evidenceRecall3=sum(r<=3 for r in evidence)/n,
                mrr=round(sum(1/r for r in ranks)/n,5),recall3=sum(r<=3 for r in ranks)/n,
                embeddingMs=delta["embeddingMs"],rerankMs=delta["rerankMs"]),orders


cold,first=sweep()
warm,second=sweep()
if first!=second or state.read_bytes()!=original:raise RuntimeError("检索排序或索引发生变化")
digest=hashlib.sha256(original+json.dumps(first).encode()).hexdigest()
print(json.dumps(dict(cold=cold,warm=warm,rankingDigest=digest)))
