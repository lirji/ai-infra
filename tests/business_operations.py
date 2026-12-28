"""业务诊断的隔离键、并发计时、摘要脱敏和双库拒写路径。"""
import json
import sys
import tempfile
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path("scripts").resolve()))
from business_operations import operations
import business_replica as replica

events=[]
ledger=[]
for i,(tenant,start) in enumerate((("private-a",12),("private-b",4),("private-a",10))):
    events.append(dict(tenant=tenant,user="private-user",run="private-run",app="agent",step="chat",
                       request=i,at=start,input=2,output=4))
    ledger.append(dict(id=i,duration=5,estimated_usd=Decimal("0.000002")))
data=operations(events,ledger)
assert "private" not in json.dumps(data)
assert data["usd"]=="0.000006" and Decimal(data["usdPerTask"])==Decimal("0.000003")
trace,=data["traces"]
assert data["distribution"]["user"]==dict(count=2,total="0.000006",peak="0.000004")
assert trace["ms"]==7 and [s["start"] for s in trace["spans"]]==[0,2]
assert data["apps"][0]["tokens"]==18

with tempfile.TemporaryDirectory() as tmp:
    replica.ROOT=Path(tmp)
    (replica.ROOT/"budget").mkdir()
    owner=replica.ROOT/"budget/owner"
    run=str(uuid.uuid4())
    for actor,status,allow in [("docker","ok",False),("native","different",False),("native","ok",True)]:
        owner.write_text(actor)
        with patch.object(replica,"replicas",return_value=dict(status=status)),patch.object(
                replica,"append",return_value=True) as append:
            try:
                replica.check(run)
            except RuntimeError:
                assert not allow
            else:
                assert allow
            assert append.called==allow
print("PASS 项目隔离与时间线、重复任务计费和双库差异拒写")

from business_manifest import capture, write
import hashlib
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    (root/"src").mkdir()
    for name in ["gateway","src/agent.py"]+[str(n)+".jar" for n in range(7)]:
        (root/name).write_text("fixture")
    catalog=root/"catalog"
    catalog.write_text(json.dumps(dict(active=dict(catalog=[],digest=hashlib.sha256(b"[]").hexdigest()))))
    targets={k:dict(project=n,allowedSources=["public"]) for n,k in enumerate(("oracle","candidate"),1)}
    read=lambda sql:json.dumps(dict(model="gpt-4.1",revision=1,prompt=0,deployment=str(uuid.UUID(int=1))))
    def freeze():
        return capture(root,catalog,Path("tests/business"),targets,read)
    manifest=freeze()
    output=root/"frozen"
    write(output,manifest)
    try:write(output,manifest)
    except FileExistsError:pass
    else:raise AssertionError("不应覆盖既有快照")
    (root/"src/agent.py").write_text("changed")
    assert freeze()["candidate"]["artifactDigest"]!=manifest["candidate"]["artifactDigest"]
    targets["oracle"]["allowedSources"]=[]
    try:freeze()
    except ValueError:pass
    else:raise AssertionError("空来源应拒绝")
print("PASS 制品漂移检测、清单不可覆盖与来源限制")

import runpy
recover=runpy.run_path("scripts/test-business-stack")["recover"]
containers={"analytics":"id-a","mysql":"id-b"}
for status,allowed in [("exited running",True),("running exited",False),("paused running",False)]:
    a,b=status.split()
    with patch.dict(recover.__globals__,docker=lambda *args: f"id-a {a}\nid-b {b}" if args[0]=="inspect" else starts.append(args)):
        starts=[]
        try:assert recover(containers)==["analytics"]
        except RuntimeError:assert not allowed
        assert starts==([("start","id-a")] if allowed else [])
print("PASS 修复仅限归属明确的已退出无状态应用")

import sqlite3
from business_latency import compare,CACHE
with tempfile.TemporaryDirectory() as tmp:
    home=Path(tmp)
    (home/"chat.env").write_text("INTERNAL_JWT_SECRET=test")
    file=home/"synthetic.db"
    db=sqlite3.connect(file)
    with db:
        db.execute("create table scores (digest blob primary key,payload text not null)")
        db.execute("insert into scores values(?,?)",(b"original","before"))
    def local(*args,**kwargs):
        if args[0]=="logs":return ""
        if args[1]=="-i":
            assert args[3:10]==("timeout","--foreground","-k","2","240","python","-c") and kwargs["timeout"]==245
            assert db.execute("select count(*) from scores").fetchone()[0]==0
            raise RuntimeError("模拟冷检索失败")
        assert args[-3]==CACHE
        with patch.object(sys,"argv",["local",*args[-2:]]):
            exec(CACHE.replace("/memo/synthetic.db",str(file)),{})
    try:compare(local,dict(rank="local",index="local",knowledge_text="app"),home)
    except RuntimeError as e:assert str(e)=="模拟冷检索失败"
    else:raise AssertionError("缺少失败回报")
    assert db.execute("select * from scores").fetchall()==[(b"original","before")]
    nodes=dict(rank="local",index="local",knowledge_text="app")
    def trial(cold=300,warm=50,signature="same",evidence=.98958):
        common=dict(cases=48,requests=51,mrr=.98958,recall3=1,evidenceMRR=evidence,evidenceRecall3=1)
        return json.dumps(dict(cold=dict(common,hits=0,p95Ms=cold,rerankPairs=12),
                               warm=dict(common,hits=51,p95Ms=warm,rerankPairs=0),rankingDigest=signature))
    def series(reports,logs):
        def engine(*args,**kwargs):
            if args[0]=="logs":return next(logs)
            if args[1]=="-i":
                assert not db.execute("select count(*) from scores").fetchone()[0]
                with db:db.execute("insert into scores values(?,?)",(b"sample","cached"))
                return next(reports)
            local(*args,**kwargs)
            return "1000000 500000" if args[-1]=="start" else "4000000 6500000"
        return compare(engine,nodes,home,2)
    for slow in (trial(),trial(300.01),trial(warm=50.01)):
        pair=series(iter([slow,trial()]),iter([""]*3))
        assert pair["rounds"][0]["modelThread"]==dict(cpuMs=3,runnableWaitMs=6)
        assert pair["targetMet"]==(slow==trial()) and len(pair["rounds"])==2
    for second,log in [(trial(evidence=.75),""),(trial(signature="other"),""),(trial(),"rerank failed; preserving initial retrieval order")]:
        try:series(iter([trial(),second]),iter(["","",log]))
        except ValueError:pass
        else:raise AssertionError("排序漂移或重排降级应拒绝")
    assert db.execute("select * from scores").fetchall()==[(b"original","before")]
    db.close()
print("PASS 冷热多轮独立缓存、阈值、排序漂移、降级与异常复原")

# 工具与订单读取嵌套，不能重复累计费用或串入别人的任务。
events2=[dict(e,app="agentscope") for e in events]
tool=dict(tenant="private-a",user="private-user",run="private-run",tool="order_query",
          at=18,durationUs=5500,storeUs=250,status=404)
timed=operations(events2,ledger,[tool])
assert timed["usd"]==data["usd"] and timed["toolCalls"]==1
assert timed["traces"][0]["spans"][-1]["storeMs"]==.25 and "private" not in json.dumps(timed)
for invalid in [dict(user="other"),dict(tenant="other"),dict(storeUs=5501),dict(status=500)]:
    try:operations(events2,ledger,[dict(tool,**invalid)])
    except ValueError:pass
    else:raise AssertionError("错误的工具跨度被采纳")
print("PASS 工具与订单读取归属及时间约束")

teardown=recover.__globals__["teardown"]
first,second="a"*64,"b"*64
for actual,existing,allowed in [({second},"",True),(set(),"",True),
                                ({second},first,False),({second,"c"*64},second,False)]:
    removes=[]
    def engine(*args,**kwargs):
        if args[0]=="ps":
            assert "id="+first in args and (("id="+second in args)==(second not in actual))
            return existing
        removes.append(args)
    with patch.dict(teardown.__globals__,docker=engine),patch("shutil.rmtree") as cleanup:
        try:assert teardown({"one":first,"two":second},actual)==dict(stopped=True)
        except RuntimeError:assert not allowed
        assert cleanup.called==allowed
        assert removes==([("rm","-fv",second)] if allowed and actual else [])
print("PASS 隔离栈中断回收与归属异常拒绝")
