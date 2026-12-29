"""只在 budget.py 管理的短期数据库验证真实 HTTP 身份、角色、资源属性与撤权。"""
import base64,os,time,concurrent.futures
from datetime import datetime,timezone,timedelta
from check import call

def verify_tenants(base):
    url=base+"/admin/v1"
    passwords={"admin":os.environ["ADMIN_PASSWORD"],"team":os.environ["TEAM_PASSWORD"]}
    def request(path="",body=None,status=200,login="admin"):
        auth=base64.b64encode((login+":"+passwords[login]).encode()).decode()
        return call(url+path,body,{"Authorization":"Basic "+auth,"X-Nexus":"console","X-Role":"admin","X-Tenant":"alpha"},status)
    def change(code,version,action,actor="admin",status=200,**kw):
        return request("/tenancy/"+code,dict(action=action,version=version,**kw),status,actor)
    create=dict(code="east",title="东区",project="主项目",budget=2)
    request("/tenancy",create,403,"team")
    request("/tenancy",dict(create,budget=0),400)
    east=request("/tenancy",create)["project"]
    request("/tenancy",create,409)
    west=request("/tenancy",dict(create,code="west",title="西区"))["project"]
    sub=change("east",1,"PROJECT",name="子项目",budget=1)["project"]
    passwords["leader"]=change("east",2,"CREATE",login="leader",role="OWNER")["password"]
    change("east",3,"CREATE","leader",403,login="boss",role="OWNER")
    change("east",3,"CREATE","leader",409,login="worker",role="OPERATOR",project=west)
    passwords["worker"]=change("east",3,"CREATE","leader",login="worker",role="OPERATOR",project=east)["password"]
    change("west",1,"ASSIGN",login="worker",role="FINANCE")
    change("east",3,"REMOVE","leader",409,login="worker")
    change("east",4,"SUSPEND","leader",403)
    detail=request("/tenancy/east",login="leader")
    assert detail["scope"]["version"]==4
    assert detail["projects"]==[{"id":east,"name":"主项目"},{"id":sub,"name":"子项目"}]
    assert detail["builtins"]["OPERATOR"]==["KEYS","MONITOR","WORKSPACE"]
    assert detail["builtins"]["FINANCE"]==["BILLING"]
    assert "MEMBERS" in detail["builtins"]["OWNER"]
    request("/tenancy/west",status=403,login="leader")
    request("/tenancy/east",status=403,login="worker")
    def get(p,path="",body=None,status=200,login="worker"):
        return request("/projects/"+str(p)+path,body,status,login)
    assert {p["id"] for p in get(east)["projects"]}=={east,west}
    get(sub,status=403)
    get(1,status=403)
    get(east,"/ops/billing",status=403)
    get(west,status=403)
    get(west,"/ops/billing")
    get(west,"/keys",dict(hours=1,label="禁止创建"),403)
    get(east,"/models",dict(provider="openai",model="gpt-4.1-mini"),403)
    get(east,"/models",dict(provider="openai",model="gpt-4.1-mini"),login="leader")
    key=get(east,"/keys",dict(hours=2,label="撤权测试"))
    other=get(east,"/keys",dict(hours=2,label="负责人"),login="leader")
    get(east,"/keys/"+other["id"]+"/revoke",{},403)
    def lower(i):
        try:change("east",4,"ASSIGN","leader",login="worker",role="VIEWER");return 1
        except AssertionError as e:
            if e.args[0][1]!=409:raise
            return 0
    with concurrent.futures.ThreadPoolExecutor(2) as pool:assert sum(pool.map(lower,range(2)))==1
    keys={k["id"]:k for k in get(east,login="leader")["keys"]}
    assert keys[key["id"]]["revoked"] and keys[other["id"]]["active"]
    get(east,status=403)
    get(east,"/ops/live")
    get(east,"/keys",dict(hours=1,label="禁止"),403)
    get(west,"/ops/billing")
    change("east",5,"ASSIGN","leader",400,login="worker",role="OPERATOR",expires="2000-01-01T00:00:00Z")
    expiry=datetime.now(timezone.utc)+timedelta(seconds=4)
    change("east",5,"ASSIGN","leader",login="worker",role="OPERATOR",expires=expiry.isoformat())
    temp=get(sub,"/keys",dict(hours=24,label="短时"))
    assert next(k for k in get(sub)["keys"] if k["id"]==temp["id"])["active"]
    time.sleep(max(0,(expiry-datetime.now(timezone.utc)).total_seconds())+.2)
    get(sub,status=403)
    get(sub,"/pulse",status=403)
    assert not next(k for k in get(sub,login="leader")["keys"] if k["id"]==temp["id"])["active"]
    change("east",6,"REMOVE","leader",login="worker")
    change("east",7,"SUSPEND")
    get(east,status=403,login="leader")
    get(east,"/pulse",status=403,login="admin")
    get(east,"/pulse",status=403,login="leader")
    change("east",8,"ENABLE")
    assert all(not k["active"] for k in get(east,login="leader")["keys"])
    assert len(request("/tenancy/east")["events"])==9
    # 并发撤权和签发只允许先发后撤或拒发，不能遗留有效密钥。
    change("west",2,"ASSIGN",login="worker",role="OPERATOR")
    def issue():
        try:return get(west,"/keys",dict(hours=1,label="并发签发"))["id"]
        except AssertionError as e:
            if e.args[0][1]!=403:raise
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        pending=pool.submit(issue)
        change("west",3,"REMOVE",login="worker")
        pending.result()
    assert not any(k["active"] for k in get(west,login="admin")["keys"])
    assert request("/tenancy",login="worker")["projects"]==[]
    print("RBAC + ABAC scope, finance, expiration, credential ownership, concurrent changes and suspension OK")

    # 自定义角色、跨项目集合和角色修订必须共同约束签发与实际访问。
    custom=dict(role="C_AUDIT",name="审计运营",hours=2,actions=["KEYS","BILLING"])
    change("east",9,"ROLE","leader",400,**dict(custom,actions=["SYSTEM"]))
    change("east",9,"ROLE","leader",**custom)
    third=change("east",10,"PROJECT",name="第三项目",budget=1)["project"]
    attrs=dict(login="worker",role="C_AUDIT")
    for ids,status in (([],400),([east,east],400),([east,west],409)):
        change("east",11,"ASSIGN","leader",status,projects=ids,**attrs)
    future=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    change("east",11,"ASSIGN","leader",projects=[third,east],starts=future,**attrs)
    get(east,status=403)
    get(east,"/pulse",status=403)
    change("east",12,"ASSIGN","leader",projects=[third,east],**attrs)
    change("east",13,"DELETE_ROLE","leader",409,role="C_AUDIT")
    scopes=request("/tenancy",login="worker")["projects"]
    assert {p["id"] for p in scopes}=={east,third}
    assert set(scopes[0]["permissions"])=={"WORKSPACE","MONITOR","KEYS","BILLING"}
    assert get(east)["projects"]==scopes
    assert get(east,"?view=SHELL")["projects"]==[]
    get(sub,status=403)
    get(sub,"/pulse",status=403)
    get(third,"/pulse")
    get(third,"/ops/billing")
    get(third,"/models",dict(provider="openai",model="gpt-4.1-mini"),403)
    issued=get(east,"/keys",dict(hours=720,label="上限"))
    item=next(k for k in get(east)["keys"] if k["id"]==issued["id"])
    assert 0<(datetime.fromisoformat(item["expires"].replace("Z","+00:00"))-datetime.now(timezone.utc)).total_seconds()<=7201
    change("east",13,"ROLE","leader",**dict(custom,actions=["MONITOR"]))
    get(east,status=403)
    get(third,"/pulse",status=403)
    get(third,"/ops/live")
    get(third,"/ops/billing",status=403)
    assert next(k for k in get(east,login="leader")["keys"] if k["id"]==issued["id"])["revoked"]
    change("east",14,"ROLE","leader",**dict(custom,actions=["WORKSPACE"]))
    assert not get(east)["keys"]
    get(east,"/keys",dict(label="只读",hours=1),403)
    change("east",15,"REMOVE","leader",login="worker")
    change("east",16,"DELETE_ROLE","leader",role="C_AUDIT")
    assert not request("/tenancy/east")["roles"]
    print("Custom role, explicit project set, time attributes, key cap and revision revocation OK")
