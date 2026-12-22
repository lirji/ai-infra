"""联合发布的写前版本约束、回查与归属。无网络。"""
from copy import deepcopy
import json
import sys
from pathlib import Path
import uuid

sys.path.insert(0,str(Path("scripts").resolve()))
from business_publish import plan,apply

app,agent,route=(str(uuid.uuid4()) for _ in range(3))
draft=dict(id=app,revision=3,mine=True,kind="app",state="DRAFT",title="private",config=dict(model=agent))
assets={route:dict(id=route,revision=5,kind="route",state="TEAM",config=dict(model="chat-default",provider="openai")),
        "release-target?alias=chat-default":dict(project=1,model="gpt-4.1"),
        agent:dict(id=agent,revision=4,kind="agent",state="TEAM",config=dict(model=route,prompt="private"))}
history=[draft]
writes=[]
evidence=dict(project=1,model="gpt-4.1",run=str(uuid.uuid4()),revision=3)


def gate(project):
    assert project==1
    return deepcopy(evidence)


def call(path,body=None):
    if path==app+"/history":
        return deepcopy(history)
    if not body:
        return deepcopy(assets[path])
    assert path==app+"/release" and body["expected"]==3
    writes.append(path)
    history.insert(0,dict(draft,state="TEAM",revision=4,config=dict(model=agent,pins=body["pins"])))
    raise TimeoutError


def blocked(target,field,value):
    before=deepcopy(target)
    target[field]=value
    try:apply(call,gate,frozen)
    except ValueError:pass
    else:raise AssertionError("未阻止过期发布")
    finally:
        target.clear()
        target.update(before)


frozen=plan(call,gate,1,app,"TEAM")
assert "private" not in json.dumps(frozen)
blocked(assets[agent],"state","PERSONAL")
blocked(assets[route],"revision",6)
blocked(draft,"mine",False)
blocked(evidence,"revision",4)
blocked(assets["release-target?alias=chat-default"],"project",2)
blocked(assets["release-target?alias=chat-default"],"model","gpt-4.1-mini")
blocked(assets[route]["config"],"fallback","chat-default-fallback")
blocked(draft,"title","modified")
assert not writes
assert apply(call,gate,frozen)==apply(call,gate,frozen)
blocked(history[0],"mine",False)
blocked(assets["release-target?alias=chat-default"],"project",2)
assert len(writes)==1
print("PASS 联合发布拒绝越权和版本漂移，写入断连后查单无重复")
