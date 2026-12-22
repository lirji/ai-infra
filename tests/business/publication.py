"""复用真实工作台 HTTP，合成批准信号只在本隔离进程内存在。"""
import sys
import time
import jwt

secret=sys.stdin.read()
now=int(time.time())
os.environ["WORKSPACE_PORT"]="8081"
os.environ["WORKSPACE_TOKEN"]=jwt.encode(
    dict(sub="tenantA",uid="release-"+uuid.uuid4().hex,dept="lab",scopes=["chat","agent","role-admin","ingest"],
         token_use="internal_access",iss="langchain4j-platform",aud=["platform-internal"],
         jti=str(uuid.uuid4()),iat=now,exp=now+120),secret,algorithm="HS256",headers={"kid":"platform-internal-v1"})
route,agent,app=(str(uuid.uuid4()) for _ in range(3))
def save(key,expected,kind,config,state="TEAM"):
    return workspace(key,dict(expected=expected,kind=kind,title="合成发布",config=config,state=state))
config=dict(model="chat-default",provider="openai",rpm=10)
save(route,0,"route",config)
save(agent,0,"agent",dict(model=route,prompt="仅限合成问题",tool="none"))
save(app,0,"app",dict(model=agent),"DRAFT")
def gate(project):
    return dict(project=project,model="gpt-4.1",run="SANDBOX")
try:plan(workspace,gate,22,app,"TEAM")
except ValueError as error:
    if str(error)!="工作台项目或型号与批准版本不匹配":raise
else:raise RuntimeError("同型号跨项目未拒绝")
frozen=plan(workspace,gate,21,app,"TEAM")
save(route,1,"route",config)
try:apply(workspace,gate,frozen)
except ValueError as error:
    if str(error)!="发布计划已失效":raise
else:raise RuntimeError("资源版本变化未阻止发布")
frozen=plan(workspace,gate,21,app,"TEAM")
puts=[]
def dropped(path,body=None):
    row=workspace(path,body)
    if body:
        puts.append(path)
        raise TimeoutError
    return row
one=apply(dropped,gate,frozen)
two=apply(dropped,gate,frozen)
if one!=two or one["revision"]!=2 or puts!=[app+"/release"]:
    raise RuntimeError("提交回查重复写入")
print(json.dumps(dict(mode="SANDBOX",writes=len(puts),revision=two["revision"],stale="blocked")))
