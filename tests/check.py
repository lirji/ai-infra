"""仅操作项目自建的本地验证工作区，真实供应商禁用。"""
import urllib.request as url,urllib.error,base64,os,json,uuid,time,concurrent.futures
admin="http://127.0.0.1:19100/admin/v1/projects/"
gateway="http://127.0.0.1:19102/v1/"
def call(target,body=None,headers=None,status=200,raw=False):
    req=url.Request(target,None if body is None else json.dumps(body).encode(),{"Content-Type":"application/json",**(headers or {})})
    try:
        resp=url.urlopen(req,timeout=10)
    except urllib.error.HTTPError as error:
        resp=error
    assert resp.status==status,(target,resp.status,status)
    if raw:
        return resp
    data=resp.read()
    return json.loads(data) if data else None

def manage(path="",body=None,status=200,p=2,user="team"):
    identity=user+":"+os.environ[user.upper()+"_PASSWORD"]
    return call(admin+str(p)+path,body,{"Authorization":"Basic "+base64.b64encode(identity.encode()).decode(),"X-Nexus":"console"},status)

def wait(fn):
    for _ in range(65):
        if fn():return
        time.sleep(.15)
    raise AssertionError(fn)

def key():
    item=manage("/keys",dict(label="自动验证",hours=1))
    wait(lambda:manage()["policy"]["ack"]>=item["version"])
    return item

def ask(item,content="你好",stream=False,status=200,raw=False):
    return call(gateway+"chat/completions",dict(model="nexus-chat",stream=stream,messages=[dict(role="user",content=content)]),
        {"Authorization":"Bearer "+item["secret"]},status,raw)

def publish(target,rev):
    return dict(deployment=target,expected=rev,idem=str(uuid.uuid4()))

def run():
    manage(status=403,p=1)
    other=manage(p=1,user="admin")
    w=manage()
    base=w["history"][0]
    assert base["provider"]=="mock"
    r=base["revision"]
    manage("/revisions",publish(other["models"][0]["id"],r),404)
    item=key()
    try:
        assert all("digest" not in k for k in manage()["keys"])
        reqs=[publish(base["id"],r) for _ in range(2)]
        def post(b):
            try:return manage("/revisions",b)
            except AssertionError as e:
                if e.args[0][1]!=409:raise
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results=list(pool.map(post,reqs))
        assert sum(bool(i) for i in results)==1,results
        body=reqs[0 if results[0] else 1]
        assert manage("/revisions",body)["revision"]==r+1
        manage("/revisions",dict(body,expected=0),409)
        print("T05/06 isolation, CAS and replay OK")
        assert ask(item)["model"]=="nexus-chat"
        res=ask(item,stream=True,raw=True)
        first=res.readline()
        assert "你好" in first.decode()
        assert res.read().count(b"[DONE]")==1
        assert b"[DONE]" not in ask(item,"!eof",True,raw=True).read()
        assert b"[DONE]" in ask(item,"!unknown",True,raw=True).read()
        ask(item,"!429",status=429)
        ask(item,"!timeout",status=504)
        ask(item,"x"*67000,status=413)
        conns=[ask(item,"!slow",True,raw=True) for _ in range(8)]
        ask(item,status=429)
        for c in conns:c.close()
        wait(lambda:call("http://127.0.0.1:19103")["active"]==0)
        assert ask(item)["usage"]["prompt_tokens"]==8
        wait(lambda:len([x for x in manage()["usage"] if x["key_id"]==item["id"]])==15)
        rows=[x for x in manage()["usage"] if x["key_id"]==item["id"]]
        assert sum(x["outcome"]=="CANCELLED" for x in rows)==8
        assert any(x["outcome"]=="SUCCEEDED" and x["input_tokens"] is None for x in rows)
        print("T02/03/04 SSE, cancellation, limits, timeout and usage OK")
    finally:
        result=manage("/keys/"+item["id"]+"/revoke",{})
        wait(lambda:manage()["policy"]["ack"]>=result["version"])
        ask(item,status=401)
        print("T07 revocation OK")

if __name__=="__main__":
    run()
