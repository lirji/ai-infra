"""真实工作区双网关验收。只修改临时密钥的预算，验证完立即撤销。"""
from concurrent.futures import ThreadPoolExecutor
from check import wait, manage, call
from live import api


def send(port,key,prompt,status=200,**extra):
    h={"Authorization":"Bearer "+key["secret"],"X-Nexus-Route":"auto",**extra}
    body=dict(model="nexus-chat",max_tokens=64,messages=[dict(role="user",content=prompt)])
    with call(f"http://127.0.0.1:{port}/v1/chat/completions",body,h,status,True) as r:
        r.read()
        return r.headers


def run():
    assert api()["live"]
    manage("/platform",p=1,status=403)
    assert not manage("/platform")["keys"]
    manage("/platform/policy",manage("/platform")["policy"],403)
    key=api("/keys",dict(label="双网关验证",hours=1))
    try:
        wait(lambda:len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=key["version"]])==2)
        cap=dict(id=key["id"],previous=0,amount=.0000001)
        api("/platform/cap",cap)
        manage("/platform/cap",cap,409,1,"admin")
        ports=(19102,19109)
        for port in ports:
            send(port,key,"只回答 OK",429)
        api("/platform/cap",dict(id=key["id"],previous=.0000001,amount=0))
        version=api()["policy"]["version"]
        wait(lambda:len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=version])==2)
        def ask(port):
            return send(port,key,"只回答 OK",**{"X-Nexus-Cache":"semantic"})
        with ThreadPoolExecutor(2) as pool:
            pair=list(pool.map(ask,ports))
        assert {r["X-Nexus-Gateway"] for r in pair}=={"A","B"}
        print("cache",[(r["X-Nexus-Cache"],r["X-Cache-Source"]) for r in pair])
        assert sorted(r["X-Nexus-Cache"] for r in pair)==["hit","miss"]
        assert any(r["X-Cache-Source"] in ("merged","redis") for r in pair)
        assert {ask(x)["X-Cache-Source"] for x in ports}=={"memory","redis"}
        assert send(19120,key,"分布式系统中，3个副本的多数派是多少？只输出数字。")["X-Route-Reason"].endswith("quality")
        print("dual admission, shared cache, quality route and permission checks OK")
    finally:
        api("/keys/"+key["id"]+"/revoke",{})


if __name__=="__main__":
    run()


def evaluate(api,high,low):
    """只在临时灰度内切换策略，结束时以版本号恢复观察模式。"""
    original=api("/platform")["policy"]
    assert original["shadow"] and original["gap"]==2
    api("/platform/policy",dict(original,shadow=False))
    try:
        api("/platform/policy",original,409)
        target=api()["policy"]["version"]
        wait(lambda:len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=target])==2)
        for key,question,expected,reason in (
            (low,"Java int 1+1 是多少？只输出数字","gpt-4.1-mini","economy"),
            (low,"分布式系统3个副本的多数派是多少？只输出数字","gpt-4.1","quality"),
            (high,"分布式系统3个副本的多数派是多少？只输出数字","gpt-4.1-mini","shadow_quality")):
            h=send(19120,key,question)
            assert h["X-Route-Reason"]==reason,h["X-Route-Reason"]
            path="?trace="+h["X-Request-Id"]
            wait(lambda:api(path)["usage"])
            row=api(path)["usage"][0]
            assert row["model"]==expected and row["outcome"]=="SUCCEEDED"
            print(reason,expected,row["estimated_usd"])
    finally:
        api("/platform/policy",dict(original,version=original["version"]+1))
