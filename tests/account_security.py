"""仅在临时 PostgreSQL 内使用随机密码，验证设备、审计、角色与应急保护。"""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import secrets
from urllib.request import urlopen, Request
from urllib.error import HTTPError

def account_security(base):
    root=base+"/admin/v1/"
    sizes={}
    def basic(name,password):
        return {"Authorization":"Basic "+base64.b64encode(f"{name}:{password}".encode()).decode()}
    admin=basic("admin",os.environ["ADMIN_PASSWORD"])
    team=basic("team",os.environ["TEAM_PASSWORD"])
    def call(headers,path="account",body=None,status=200,agent="Firefox/100 (Windows)",method=None):
        req=Request(root+path,headers={**headers,"X-Nexus":"console","User-Agent":agent,
            "Content-Type":"application/json"},data=json.dumps(body).encode() if body is not None else None,method=method)
        try:
            res=urlopen(req,timeout=8)
        except HTTPError as error:
            res=error
        with res:
            assert res.status==status,(path,status,res.status)
            if status>=400 or status==204:return
            raw=res.read()
            data=json.loads(raw)
            if path in ("account","account?view=summary"):
                sizes[path]=len(raw)
            if path=="session?bootstrap=true":
                assert data["expiresAt"]
                return {"Authorization":"Nexus "+data["id"],"Cookie":res.headers["Set-Cookie"].split(";")[0]}
            return data

    def login(auth,agent="Firefox/100 (Windows)"):
        return call(auth,"session?bootstrap=true",{},agent=agent)
    a=login(admin)
    other=login(admin,"Chrome/100 (Android)")
    user=login(team)
    call(admin,status=403)
    call(user,"account/events",status=403)
    call(admin,"account?view=summary",status=403)
    call(a,"account?view=unknown",status=400)
    info=call(a)
    brief=call(a,"account?view=summary")
    assert set(brief)=={"profile","alert"} and brief["alert"]["event"]=="LOGIN"
    assert not {"actor","login","id","fingerprint"}.intersection(brief["alert"])
    assert call(user,"account?view=summary&login=admin")=={"profile":{}}
    devices=call(a,"account?view=devices")
    assert "events" not in devices and devices["devices"]==info["devices"]
    history=call(a,"account?view=history")
    assert "devices" not in history and history["events"]==info["events"]
    assert sizes["account?view=summary"]<sizes["account"]
    print("account all/summary bytes",sizes["account"],sizes["account?view=summary"],flush=True)
    assert len(info["devices"])==2 and info["events"][0]["warning"]
    assert not {"subject","fingerprint","binding"}.intersection(info["devices"][0])
    target=info["devices"][1]["id"]
    call(user,"account/terminate",{"id":target},409)
    call(a,"account/terminate",{"id":info["devices"][0]["id"]},409)
    call(a,"account/terminate",{},400)
    call(a,"account/profile",{"nickname":"管理员","avatar":"blue"},204)
    assert call(other)["profile"]["nickname"]=="管理员" and not call(user)["profile"]
    call(a,"account/profile",{"nickname":"管理员","avatar":"external"},400)
    def terminate(_):
        try:call(a,"account/terminate",{"id":target});return 1
        except AssertionError as error:
            if error.args[0][2]!=409:raise
            return 0
    with ThreadPoolExecutor(2) as pool:assert sum(pool.map(terminate,range(2)))==1
    call(other,status=401)
    for view in ("summary","devices","history"):
        call(other,"account?view="+view,status=401)
    assert call(a,"account?view=summary")["profile"]["nickname"]=="管理员"
    b,c=login(admin),login(admin)
    assert call(a,"account/terminate",{"others":True})=={"count":2}
    for old in (b,c):call(old,status=401)
    call(user)
    call(user,"session",status=204,method="DELETE")
    call(user,status=401)
    assert call(a,"account/events")[0]["event"]=="LOGOUT"
    print("设备归属、并发撤销、自助全退、资料隔离、审计和新环境提醒通过",flush=True)

    tenant="tenancy/beta"
    def change(action,**data):
        version=call(a,tenant)["scope"]["version"]
        return call(a,tenant,dict(version=version,action=action,**data))
    role=dict(role="C_LIMITED",name="仅签发",actions=["KEY_ISSUE"],hours=1)
    change("ROLE",**role)
    password=change("CREATE",login="limited",role=role["role"],projects=[2])["password"]
    limited=login(basic("limited",password))
    preview=tenant+"/preview?login=limited"
    assert call(a,preview)["projects"]==call(limited,"tenancy")["projects"]
    call(limited,preview,status=403)
    call(a,"tenancy/alpha/preview?login=limited",status=403)
    keys="projects/2/keys"
    key=call(limited,keys,dict(hours=1,label="仅签发"))
    call(limited,keys+"/"+key["id"]+"/revoke",{},403)
    call(limited,"projects/2/models",dict(provider="openai",model="gpt-4.1-mini"),403)
    change("ROLE",**dict(role,actions=["KEY_REVOKE"]))
    call(limited,keys,dict(hours=1,label="拒绝"),403)
    change("REMOVE",login="limited")
    assert not call(limited,"tenancy")["projects"]
    call(limited,"projects/2/pulse",status=403)
    print("项目范围、成员预览、细分动作和即时撤权通过",flush=True)

    invalid=basic("admin",secrets.token_urlsafe())
    for _ in range(5):call(invalid,"identity",status=401)
    call(admin,"identity",status=429)
    assert call(a)["events"][0]["event"]=="LOCKED"
    call(team,"identity")
    print("应急连续失败锁定、其他用户和既有会话隔离通过",flush=True)
