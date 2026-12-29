"""仅针对临时空库的本机控制面运行，禁止连接现有工作区。"""
import base64,json
import uuid
from concurrent.futures import ThreadPoolExecutor
import hashlib
import time
from datetime import datetime
from budget import HEADERS
import http.cookiejar
import os
import urllib.request
import check


def admin(path,body=None,status=200):
    return check.manage(path,body,status,1,"admin")

def login(root):
    jar=http.cookiejar.CookieJar()
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)))
    basic=base64.b64encode(("admin:"+os.environ["ADMIN_PASSWORD"]).encode()).decode()
    token=check.call(root+"session",{},{"Authorization":"Basic "+basic,"X-Nexus":"console"})
    return {"Authorization":"Nexus "+token["id"],"X-Nexus":"console"}

def intelligence(base):
    root=base+"/admin/v1/"
    check.admin=root+"projects/"
    settings="/governance/settings"
    assert admin("/governance/sessions")==[] and admin(settings)["history"]==[]
    for minutes in (15,60,1440,10080,43200):
        trend=admin("/governance/trends?minutes="+str(minutes))
        assert trend["previous"]==0 and not trend["discounts"]
    admin("/governance/trends?minutes=99",None,400)
    assert "slow" in admin("/governance/database") and not admin("/governance/flow")
    # 验证新旧协议、成员实时授权、凭证撤销和版本更新均出自同一次读取。
    url=base+"/internal/v1/snapshots/current"
    check.call(url,headers={"X-Service":"invalid"},status=403)
    assert check.call(url,headers=HEADERS)["keys"]==[]
    check.manage("/pulse",p=1,status=403)
    assert check.manage("/pulse",p=2)["policy"]["version"]==admin("/pulse")["policy"]["version"]
    key=admin("/keys",dict(label="临时快照",hours=1))
    assert "digest" not in admin("")["keys"][0]
    for suffix in ("","?rollouts=true"):
        before=time.time()
        snapshot=check.call(url+suffix,headers=HEADERS)
        assert snapshot["version"]==key["version"] and before+13<=snapshot["until"]<=time.time()+16
        assert snapshot["rules"] and snapshot["routes"]
        assert ("percent" in snapshot["routes"][0])==bool(suffix)
        row,=snapshot["keys"]
        assert row["id"]==key["id"] and row["digest"]==hashlib.sha256(key["secret"].encode()).hexdigest()
        assert datetime.fromisoformat(row["expires"].replace("Z","+00:00")).timestamp()>time.time()
    compact=check.call(url+"?rollouts=true&compact=true",headers=HEADERS)
    assert compact["keys"]==[{k:row[k] for k in ("id","project","expires","digest")}]
    assert compact["routes"]==snapshot["routes"] and compact["rules"]==snapshot["rules"]
    assert row["active"] and not row["revoked"] and row["label"]=="临时快照"
    delta=url+"?rollouts=true&compact=true&authEpoch="+compact["authEpoch"]+"&routeEpoch="+compact["routeEpoch"]
    original=check.call(url+"?rollouts=true&compact=true",headers=HEADERS,raw=True).read()
    delta_bytes=check.call(delta,headers=HEADERS,raw=True).read()
    assert len(delta_bytes)<len(original)
    print("快照字节数",len(original),"增量",len(delta_bytes))
    unchanged=json.loads(delta_bytes)
    assert all(unchanged[name] is None for name in ("rules","routes","keys"))
    assert unchanged["version"]==compact["version"] and unchanged["until"]>=compact["until"]
    admin("/keys/"+key["id"]+"/revoke",{})
    revoked=check.call(delta,headers=HEADERS)
    assert revoked["keys"]==[] and revoked["routes"] is None and revoked["authEpoch"]!=compact["authEpoch"]
    rule=admin("/fleet")["settings"]
    admin("/fleet",dict(rule,rpm=rule["rpm"]+1))
    changed=check.call(delta.replace(compact["authEpoch"],revoked["authEpoch"]),headers=HEADERS)
    assert changed["keys"] is None and changed["routes"] and changed["rules"] and changed["routeEpoch"]!=compact["routeEpoch"]
    assert not check.call(url+"?compact=true",headers=HEADERS)["keys"]
    fresh=check.call(url,headers=HEADERS)
    assert not fresh["keys"] and fresh["version"]>key["version"]
    print("快照兼容、鉴权、租约、撤销和策略版本通过")
    old,new=[admin("/keys",dict(label=name,hours=1))["id"] for name in ("旧","新")]
    path="/keys/"+old+"/transition/"
    admin(path+old,{},400)
    check.manage(path+new,{},409)
    admin(path+new,{})
    admin(path+new,{},409)
    admin("/keys/"+new+"/transition/"+old,{},409)
    rotated=next(k for k in admin("")["keys"] if k["id"]==old)
    assert rotated["replaced_by"]==new and rotated["prior_expiry"]>rotated["expires"]
    assert 850<datetime.fromisoformat(rotated["expires"].replace("Z","+00:00")).timestamp()-time.time()<=901
    assert len(check.call(url,headers=HEADERS)["keys"])==2
    for token in (old,new):admin("/keys/"+token+"/revoke",{})
    print("同项目密钥交接、双凭证窗口、跨项目拒绝及重复提交保护通过")
    for area in ("insights","history","cost","board","recovery"):
        admin("/suite/"+area)
        if area!="recovery":check.manage("/suite/"+area,p=2,status=403)
    admin("/suite/cost?month=2030-14",None,400)
    endpoint="/suite/recovery"
    cfg=dict(version=0,samples=6,failures=3,cooldown=20,monthly=25)
    admin(endpoint,dict(cfg,failures=9),400)
    admin(endpoint,cfg)
    item=admin(endpoint)["requests"][0]
    admin(endpoint+"/"+item["id"]+"?decision=APPROVED",{},403)
    assert admin(endpoint)["plan"]["version"]==0
    check.manage(endpoint,cfg,p=2,user="team")
    row=check.manage(endpoint,p=2,user="admin")["requests"][0]
    approve=endpoint+"/"+row["id"]+"?decision=APPROVED"
    admin(approve,{},409)
    check.manage(approve,{},p=2,user="admin")
    check.manage(approve,{},409,p=2,user="admin")
    assert check.manage(endpoint,p=2,user="admin")["plan"]["version"]==1
    check.manage(endpoint,cfg,409,p=2,user="team")
    print("审批分权、陈旧配置和项目隔离通过")
    target=check.manage("/models",dict(provider="mock",model="mock-recovery"))
    canary=check.manage("/revisions",dict(check.publish(target["id"],1),percent=15))["revision"]
    ticket=check.manage("/keys",dict(label="恢复演练",hours=1))
    def usage(rev,outcome):
        request=str(uuid.uuid4())
        check.call(base+"/internal/v1/usage",dict(id=request,key=ticket["id"],project=2,
            revision=rev,outcome=outcome,duration=24,input=2,output=3,cached=0),HEADERS)
        return request
    failed=usage(canary,"FAILED")
    entry=dict(request=failed,remedy="POOL",outcome="PERSISTING")
    notes="/suite/knowledge"
    check.manage(notes,entry,403)
    admin(notes,entry,409)
    check.manage(notes,dict(entry,remedy="invalid"),400,user="admin")
    check.manage(notes,entry,user="admin")
    check.manage(notes,entry,409,user="admin")
    assert not admin(notes) and check.manage(notes,user="admin")[0]["request"]==failed
    archive="/suite/archive"
    admin(archive+"?days=1",None,400)
    batch=admin(archive+"?days=30")
    assert not batch["events"]
    admin(archive+"/prune",dict(workspace=batch["workspace"],days=30,sequences=["1"]),409)
    print("项目故障经验隔离、重复拒绝和保留期保护通过")
    for _ in range(4):usage(canary,"FAILED")
    active=check.manage()["history"][0]
    assert active["revision"]==canary and active["window"]==dict(samples=5,failures=5)
    usage(canary,"FAILED")
    rollback=check.manage()["history"][0]
    assert rollback["automatic"] and rollback["revision"]==canary+1
    check.manage("/revisions",dict(check.publish(target["id"],canary+1),percent=20),409)
    assert check.manage(endpoint)["rollbacks"][0]["state"]=="VERIFYING"
    for _ in range(5):usage(canary+1,"SUCCEEDED")
    assert check.manage(endpoint)["rollbacks"][0]["state"]=="RECOVERED"
    usage(canary,"FAILED")
    assert check.manage()["history"][0]["revision"]==canary+1
    print("已批准窗口触发回退、冷却拦截、恢复验证与迟到结果隔离通过")
    def mixed(i):
        if i%4==0:return admin("/suite/history")
        if i%4==1:return check.manage("/pulse",p=1,status=403)
        return check.manage("/pulse")
    with ThreadPoolExecutor(5) as pool:list(pool.map(mixed,range(32)))
    print("业务池约束下交叉权限心跳通过")
    h=login(root)
    path=check.admin+"1/governance/sessions"
    one,=check.call(path,None,h)
    assert one["current_session"] and not {"binding","fingerprint","subject"} & one.keys()
    end="/governance/sessions/"+one["id"]+"/terminate"
    check.call(check.admin+"1"+end,{},h,409)
    check.manage(end,{},403)
    admin(end,{})
    check.call(path,None,h,401)
    urllib.request.install_opener(urllib.request.build_opener())
    admin(end,{},409)
    old=admin(settings)["routing"]
    change=dict(version=old["version"],gap=8,cutoff=.87,warning=67,shadow=True)
    admin("/platform/policy",change)
    admin("/platform/policy",change,409)
    v=old["version"]+1
    restore=f"/platform/policy/restore?version={v}&target={v-1}"
    check.manage(restore,{},403)
    admin(restore,{})
    admin(restore,{},409)
    current=admin(settings)
    assert current["routing"]["version"]==v+1 and len(current["history"])==2
    assert all(current["routing"][k]==old[k] for k in ("gap","cutoff","warning","shadow"))
    admin("/platform/policy",dict(change,version=v+1,shadow=False),409)
    assert len(admin(settings)["history"])==2
    print("会话撤销、当前会话保护、权限、历史恢复、并发版本冲突及评测门槛通过")
