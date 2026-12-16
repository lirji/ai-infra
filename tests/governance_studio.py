"""隔离控制面跨角色、并发占位和数据集泄漏回归。"""
import time,hashlib,concurrent.futures,json,uuid,subprocess,os,sys
from budget import run,HEADERS
import check

def studio(base):
    check.admin=base+"/admin/v1/projects/"
    def admin(path="",body=None,status=200):
        return check.manage(path,body,status,p=1,user="admin")
    for area in ("guard","templates","datasets","performance","costs","diagnosis","profiles","tickets","events","daily","trace/search","quality","changes","expiry","savings"):
        check.manage("/governance/"+area,status=403)
        admin("/governance/"+area)
    model=admin("/models",dict(provider="openai",model="gpt-4.1-mini"))
    admin("/revisions",check.publish(model["id"],1))
    profile="/governance/profiles"
    d=dict(deployment=model["id"],limit=2048,streaming=False,enabled=True,version=0)
    admin(profile,dict(d,limit=-1),400)
    admin(profile,d)
    admin(profile,d,409)
    assert admin(profile)[0]["ceiling"]==2048
    check.manage(profile,d,409,p=2,user="admin")
    admin("/governance/trace/search?search=bad",status=400)
    g=dict(version=0,mode="MASK",allow="",outbound=True,injection=True,inspect=False,keyRpm=1,modelRpm=2,preference="BALANCED")
    url="/governance/guard"
    admin(url,dict(g,allow="unregistered"),400)
    admin(url,g)
    admin(url,g,409)
    assert admin(url)["guard"]["keyRpm"]==1
    snapshots=check.call(base+"/internal/v1/snapshots/current?rollouts=true",headers=HEADERS)
    assert next(x for x in snapshots["routes"] if x["project"]==1)["guardVersion"]==1
    assert next(x for x in snapshots["routes"] if x["project"]==1)["noStream"]
    endpoint=base+"/internal/v1/strategies?version="
    check.call(endpoint+"0",headers=HEADERS,status=409)
    assert check.call(endpoint+str(snapshots["version"]),headers=HEADERS)["1"]["shadow"]
    key=admin("/keys",dict(label="幂等测试",hours=1))
    t=dict(request=str(uuid.uuid4()),owner=key["id"],project=1,model="gpt-4.1-mini",fingerprint="1"*64,digest=hashlib.sha256(b"idempotency/status").hexdigest(),version=1)
    def claim(i):
        return check.call(base+"/internal/v1/gateway-ticket",dict(t,request=str(uuid.uuid4())),HEADERS)
    # 让同一自然分钟配额断言避开窗口切换，不能把新一分钟的合法请求计作超发。
    if time.time()%60>52:time.sleep(61-time.time()%60)
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        responses=list(pool.map(claim,range(6)))
    assert sum(x["state"]=="OK" for x in responses)==1
    assert len({x["original"] for x in responses if x["state"]=="DUPLICATE"})==1
    assert check.call(base+"/internal/v1/gateway-ticket",dict(t,fingerprint="2"*64),HEADERS)["state"]=="MISMATCH"
    assert len(admin("/governance/tickets"))==1
    t["digest"]="a"*64
    assert claim(9)["state"]=="LIMIT"
    t["digest"]=hashlib.sha256(b"idempotency/status").hexdigest()
    receipt=base+"/internal/v1/gateway-receipt"
    lookup=dict(project=1,owner=key["id"],request=next(x["original"] for x in responses if x["state"]=="DUPLICATE"))
    bykey=dict(project=1,owner=key["id"],digest=t["digest"])
    assert check.call(receipt,bykey,HEADERS)["request"]==lookup["request"]
    check.call(receipt,dict(lookup,digest=t["digest"]),HEADERS,400)
    assert check.call(receipt,lookup,HEADERS)["outcome"]=="UNCONFIRMED"
    second=admin("/keys",dict(label="另一凭证",hours=1))
    check.call(receipt,dict(lookup,owner=second["id"]),HEADERS,404)
    check.call(receipt,dict(lookup,project=2),HEADERS,404)
    check.call(base+"/internal/v1/gateway-ticket",dict(t,version=0),HEADERS,409)
    check.call(base+"/internal/v1/gateway-risk",dict(project=1,request=t["request"],kind="PII",action="MASK"),HEADERS)
    assert len(admin(url)["events"])==1
    assert not check.manage(url,p=2,user="admin")["events"]
    doc=dict(kind="DATASET",version=0,name="验证",body="[]")
    path="/governance/documents"
    admin(path,doc,400)
    a=dict(question="Hello",expected="hi",split="DEV")
    admin(path,dict(doc,body=json.dumps([a,dict(a,question=" HELLO ",split="HOLDOUT")])),400)
    doc["body"]=json.dumps([a])
    admin(path,doc)
    admin(path,doc,409)
    assert len(admin("/governance/datasets"))==1
    check.wait(lambda:any(x["topic"]=="CHANGE" for x in admin("/governance/events")["recent"]))
    assert not check.manage("/governance/events",p=2,user="admin")["recent"]
    if "--openai" in sys.argv:
        admin(url,dict(g,version=1,keyRpm=0,modelRpm=0))
        admin(profile,dict(d,version=1,streaming=True))
        rule=admin("/fleet")["settings"]
        admin("/fleet",dict(rule,daily_usd=0.001))
        count=1 if "--stream-only" in sys.argv else 2
        env=dict(os.environ,NEXUS_TEST_STREAM_ONLY=str(int(count==1)),NEXUS_PROVIDER="openai",NEXUS_LIVE="1",CONTROL_SERVICE_TOKEN=HEADERS["X-Service"],NEXUS_TEST_CONTROL=base,
            NEXUS_TEST_KEY=key["secret"],GOMAXPROCS="2")
        with open(".local/evolution-openai-"+uuid.uuid4().hex+".json","x") as receipt:
            try:
                subprocess.run(["go","test","-count=1","-run","^TestEvolutionFlow$","-v","."],cwd="gateway",env=env,check=True)
            finally:
                json.dump({"model":"gpt-4.1-mini","requests":admin("/governance/trace/search"),"daily":admin("/governance/daily")},receipt)
                os.environ.pop("OPENAI_API_KEY",None)
        check.wait(lambda:sum(x["topic"]=="USAGE" for x in admin("/governance/events")["recent"])==count)
        traces=admin("/governance/trace/search")
        assert len(traces)==count and admin("/governance/daily")[0]["succeeded"]==count
        assert len(admin("/governance/trace/search?search="+traces[0]["request"]))==1
        assert not check.manage("/governance/trace/search?search="+traces[0]["request"],p=2,user="admin")
    metrics=check.call(base+"/actuator/prometheus",raw=True).read()
    assert b"nexus_relay_delivered_total" in metrics and b"nexus_relay_oldest_seconds" in metrics
    if "--openai" not in sys.argv:
        # 不推理，仅测试跨凭证模型限额和同凭证热点窗口。
        admin(url,dict(g,version=1,keyRpm=0,modelRpm=2))
        t.update(version=2,model="gpt-4.1")
        def distinct(i):
            args=dict(t,owner=[key,second][i%2]["id"],request=str(uuid.uuid4()),digest=uuid.uuid4().hex*2)
            return check.call(base+"/internal/v1/gateway-ticket",args,HEADERS)["state"]
        if time.time()%60>55:time.sleep(61-time.time()%60)
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            states=list(pool.map(distinct,range(6)))
        assert states.count("OK")==2 and states.count("LIMIT")==4,states
    if "--receipt" in sys.argv:
        subprocess.run(["go","test","-race","-count=1","-run","^TestReceiptFlow$","."],cwd="gateway",
            env=dict(PATH=os.environ["PATH"],HOME=os.environ["HOME"],GOMAXPROCS="2",
                CONTROL_SERVICE_TOKEN=HEADERS["X-Service"],NEXUS_RECEIPT_CONTROL=base,NEXUS_RECEIPT_ID=lookup["request"],
                NEXUS_TEST_KEY=key["secret"],NEXUS_SECOND_KEY=second["secret"]),check=True)
    if "--ui" in sys.argv:
        for version in range(2):
            admin(path,dict(kind="PROMPT",version=version,name="公开模板",body="示例 "+str(version)))
        subprocess.run(["node","evolution-test.mjs"],cwd="nexus-console",env={
            "HOME":os.environ["HOME"],"PATH":os.environ["PATH"],"ADMIN_PASSWORD":os.environ["ADMIN_PASSWORD"],
            "EVOLUTION_CONTROL":base},check=True)
    print("profile CAS, snapshot, event projection, fingerprint, guard CAS, shared idempotency, quota, risk, cross-project isolation, dataset split OK")

if __name__=="__main__":run(studio)
