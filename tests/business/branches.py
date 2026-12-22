"""仅调用隔离栈回环地址，运行前必须有已发布的测试知识快照。"""
import json
from pathlib import Path
import sys
import time
import uuid

import httpx
import jwt

secret=sys.stdin.read()
state=json.loads(Path("/tmp/index.json").read_bytes())["active"]
actor=uuid.uuid4().hex
client=httpx.Client(timeout=25,trust_env=False)


def post(path,payload,uid=actor):
    now=int(time.time())
    claims=dict(sub="tenantA",uid=uid,dept="lab",scopes=["chat","ingest","agent","order","order.read"],
                token_use="internal_access",iss="langchain4j-platform",aud=["platform-internal"],
                jti=str(uuid.uuid4()),iat=now,exp=now+90)
    token=jwt.encode(claims,secret,algorithm="HS256",headers={"kid":"platform-internal-v1"})
    response=client.post("http://127.0.0.1:"+path,headers={"X-Internal-Token":token},json=payload)
    if response.status_code!=200:
        raise RuntimeError(f"{path} HTTP {response.status_code}")
    return response.json()


def reranks():
    return client.get("http://127.0.0.1:19109/metrics").raise_for_status().json()["reranks"]


def lookup(question,uid=actor):
    before=reranks()
    result=post("8084/rag/query",dict(query=question,category=state["category"],documentIds=state["ids"],topK=5),uid)
    if not result["hits"] or any(h["docId"] not in state["ids"] for h in result["hits"]):
        raise RuntimeError("重试越出知识范围")
    return reranks()-before


def feedback(question,reason):
    post("8084/rag/operations/feedback",dict(question=question,reason=reason,idempotencyKey=str(uuid.uuid4())))


question=next(q for row in state["catalog"] for q in row[2:] if lookup(q)==0)
feedback(question,"NO_ANSWER")
own=lookup(question)
other=lookup(question,uuid.uuid4().hex)
feedback(question,"HELPFUL")
resolved=lookup(question)
if (own,other,resolved)!=(1,0,0):
    raise RuntimeError(f"个人重试未隔离 {own}/{other}/{resolved}")

outcomes=[]
for order in ("101","99999"):
    reply=post("18085/agent/dag/run",dict(goal="按工具结果分支",tasks=[
        dict(id="a",description="核查单号"+order),
        dict(id="hit",description="说明结果",dependsOn=["a"],whenOutcome="SUCCESS"),
        dict(id="miss",description="提示补充信息",dependsOn=["a"],whenOutcome="NO_DATA")]))
    stops={r["taskId"]:r["result"]["stopReason"] for r in reply["taskResults"]}
    if stops!=dict(a="DONE",hit="DONE" if order=="101" else "BYPASSED",miss="BYPASSED" if order=="101" else "DONE"):
        raise RuntimeError(f"条件节点结果非预期 {stops}")
    calls=[(r["taskId"],step["action"],step["actionInput"],step.get("businessOutcome"))
           for r in reply["taskResults"] for step in r["result"]["steps"] if step["action"]]
    if calls!=[("a","order_query",order,"SUCCESS" if order=="101" else "NO_DATA")]:
        raise RuntimeError("工具重复执行或分支依据有误")
    expected="订单101已支付" if order=="101" else "未找到订单，请补充信息"
    if reply["synthesis"]["finalAnswer"]!=expected or not reply["acceptedByThreshold"] or len(reply["attempts"])!=1:
        raise RuntimeError(f"分支汇总或评审不符合预期 {order} answer={reply['synthesis']['finalAnswer']==expected} "
                           f"accepted={reply['acceptedByThreshold']} attempts={len(reply['attempts'])}")
    outcomes.append(stops)
print(json.dumps(dict(mode="SANDBOX",reranks=[own,other,resolved],branches=outcomes)))
