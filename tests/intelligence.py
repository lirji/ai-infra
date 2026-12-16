"""仅针对临时空库的本机控制面运行，禁止连接现有工作区。"""
import base64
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
        assert datetime.fromisoformat(row["expires"]).timestamp()>time.time()
    admin("/keys/"+key["id"]+"/revoke",{})
    fresh=check.call(url,headers=HEADERS)
    assert not fresh["keys"] and fresh["version"]>key["version"]
    print("快照兼容、鉴权、租约、撤销和策略版本通过")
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
