"""隔离控制面跨角色、并发占位和数据集泄漏回归。"""
import concurrent.futures,json,uuid
from budget import run,HEADERS
import check

def studio(base):
    check.admin=base+"/admin/v1/projects/"
    def admin(path="",body=None,status=200):
        return check.manage(path,body,status,p=1,user="admin")
    for area in ("guard","templates","datasets","performance","costs","diagnosis"):
        check.manage("/governance/"+area,status=403)
        admin("/governance/"+area)
    g=dict(version=0,mode="MASK",allow="",outbound=True,injection=True,inspect=False,keyRpm=1,modelRpm=2,preference="BALANCED")
    url="/governance/guard"
    admin(url,dict(g,allow="unregistered"),400)
    admin(url,g)
    admin(url,g,409)
    assert admin(url)["guard"]["keyRpm"]==1
    snapshots=check.call(base+"/internal/v1/snapshots/current?rollouts=true",headers=HEADERS)
    assert next(x for x in snapshots["routes"] if x["project"]==1)["guardVersion"]==1
    key=admin("/keys",dict(label="幂等测试",hours=1))
    t=dict(request=str(uuid.uuid4()),owner=key["id"],project=1,model="mock-chat",digest="f"*64,version=1)
    def claim(i):
        return check.call(base+"/internal/v1/gateway-ticket",dict(t,request=str(uuid.uuid4())),HEADERS)
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        responses=list(pool.map(claim,range(6)))
    assert sum(x["state"]=="OK" for x in responses)==1
    assert len({x["original"] for x in responses if x["state"]=="DUPLICATE"})==1
    t["digest"]="a"*64
    assert claim(9)["state"]=="LIMIT"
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
    print("guard CAS, shared idempotency, quota, risk, cross-project isolation, dataset split OK")

if __name__=="__main__":run(studio)
