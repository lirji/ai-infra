"""只在隔离容器内部通过真实应用 API 验收，令牌使用本轮独立测试密钥。"""
import json
import sys
import time
import uuid
import jwt
import httpx

secret = sys.stdin.read()
passed = []
trial = uuid.uuid4().hex


def check(name, value):
    if not value:
        raise RuntimeError("验收失败 "+name)
    passed.append(name)


def call(path, payload=None, tenant="tenantA", expected=(200,), extra=()):
    headers = {}
    if tenant:
        now = int(time.time())
        claims = dict(sub=tenant,uid="synthetic",dept="lab",scopes=["chat","agent","analytics","order","order.read","eval","workflow",*extra],
                      token_use="internal_access",iss="langchain4j-platform",aud=["platform-internal"],
                      jti=str(uuid.uuid4()),iat=now,exp=now+120)
        headers["X-Internal-Token"] = jwt.encode(claims,secret,algorithm="HS256",headers={"kid":"platform-internal-v1"})
    with httpx.Client(timeout=25,trust_env=False,headers=headers) as client:
        url = "http://127.0.0.1:"+path
        response = client.get(url) if payload is None else client.post(url,json=payload)
    if response.status_code not in expected:
        raise RuntimeError(f"{path} HTTP {response.status_code}")
    return response.json() if response.status_code==200 else None


check("legacy-tools",len(call("8085/agent/capabilities"))>0)
check("eval-gate","dualRun" in call("8089/eval/capabilities"))
call("8089/eval/retrieval",dict(cases=[]),expected=(400,))
passed.append("eval-empty-blocked")
call("8082/workflow/tasks",expected=(403,))
check("workflow-approval",isinstance(call("8082/workflow/tasks",extra=("approve",)),list))
order = call("8093/orders/101")
check("order",order["status"]=="已支付" and float(order["amount"])==1200)
call("8093/orders/101",tenant="tenantB",expected=(404,))
call("8093/orders/101",tenant=None,expected=(401,403))
call("8093/orders/99999",expected=(404,))
passed.extend(["tenant","auth","missing"])
for service in ("8081/chat?chatId="+trial,"18085/agent/chat"):
    body = {"chatId":trial} if "agent" in service else {}
    first = call(service,dict(body,message="代号青竹713，请记住"))
    second = call(service,dict(body,message="代号是什么"))
    check(service.split("?")[0],first["reply"]=="已记录" and second["reply"]=="青竹713")
sql = call("8083/analytics/sql",dict(question="测试订单总数"))
check("sql",sql["rowCount"]==1 and list(sql["rows"][0].values())==[9] and sql["answer"]=="共9笔订单"
      and sql["guardBlocked"] is False)
blocked = call("8083/analytics/sql",dict(question="测试只读拦截"))
check("write-blocked",blocked["guardBlocked"] is True and not blocked["rows"])
agent = call("18085/agent/run",dict(goal="测试查询订单101"))
step, = agent["steps"]
check("agent-order",agent["finalAnswer"]=="订单101已支付" and agent["stopReason"]=="DONE"
      and step["action"]=="order_query" and step["actionInput"]=="101" and "1200.00" in step["observation"]
      and step["businessOutcome"]=="SUCCESS")
empty = call("8081/chat?chatId="+uuid.uuid4().hex,dict(message="代号是什么"))
check("session-isolated",empty["reply"]=="没有依据")
print(json.dumps(passed))
