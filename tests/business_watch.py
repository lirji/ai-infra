"""定时任务失联与退化验证，禁止调用 Docker 或真实模型。"""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path("scripts").resolve()))
evaluate=runpy.run_path("scripts/business-watch")["evaluate"]
scope=evaluate.__globals__


def verify_readiness():
    ready=runpy.run_path("scripts/test-business-stack")["ready"]
    offline=subprocess.CalledProcessError(1,["docker","exec"])
    containers={"mock":"fixture","agent":"fixture-agent"}
    with patch("time.sleep"), patch("subprocess.check_output",side_effect=[offline,'{"agent":200}']):
        assert ready(containers)=={"agent":200}
    with patch("time.sleep"), patch("subprocess.check_output",side_effect=offline) as command:
        try:
            ready(containers)
        except subprocess.CalledProcessError:
            assert command.call_count==3
        else:
            raise AssertionError("持续失联必须失败")


def verify(folder):
    state=folder/"state.json"
    (folder/"business-stack").mkdir()
    catalog=folder/"catalog"
    catalog.write_text("[]")
    runs=[]
    stored={}
    fail_commit=True
    score=1.0
    price="1.00"

    # 在首次探测或已连续失联的情况下争锁，都不得告警、触发恢复或覆盖原有记录。
    for before in ({},{"reason":"STACK_UNAVAILABLE"}):
        state.write_text(json.dumps(before))
        scope.update(contract=lambda folder:"fixture",LOCAL=folder,STATE=state,CATALOG=catalog)
        busy=subprocess.CalledProcessError(os.EX_TEMPFAIL,["status"])
        with patch.object(subprocess,"check_output",side_effect=busy) as command:
            try:
                evaluate(False,1)
            except scope["StackBusy"]:
                assert command.call_count==1 and json.loads(state.read_text())==before
            else:
                raise AssertionError("锁争用应保留上一轮状态")
    state.unlink()

    def call(*cmd):
        if cmd[-1]=="status":
            return dict(ageHours=1)
        if cmd[-1]=="verify":
            runs.append(score)
            return dict(decision="SANDBOX",operations=dict(usdPerTask=price),quality=dict(mrr=score,recall3=1),cases=182,contract="fixture",portfolio=dict(linked=4000,customer=150,rag=200,dialog=100,agent=150,sql=150,workflow=100,security=100,fault=100),checks=["order"],p95Ms=150)
        return dict(decision="SANDBOX",profiles=dict(calls=7),paired={},agreement=1,
                    observations={s:dict(simulatedInputUnits=30) for s in ("candidate","oracle")})

    def record(sql):
        nonlocal fail_commit
        if isinstance(sql,str):
            return next((value for run,value in stored.items() if run in sql),"NEW")
        project,run,decision,_=sql
        assert project==1 and run not in stored
        stored[run]=decision
        if fail_commit:
            fail_commit=False
            raise OSError("提交后断连")
        return decision

    scope.update(contract=lambda folder:"fixture",LOCAL=folder,STATE=state,CATALOG=catalog,call=call,record=record,
                 statement=lambda project,run,decision,summary:(project,str(run),decision,summary))
    try:
        evaluate(False,1)
    except OSError:
        assert "pending" in json.loads(state.read_text())
    else:
        raise AssertionError("未复现断连")
    evaluate(False,1)
    evaluate(False,1)
    assert runs==[1] and len(stored)==1
    score=.93
    catalog.touch()
    os.utime(catalog,(20,20))
    try:
        evaluate(False,1)
    except SystemExit as error:
        assert error.code==1
    else:
        raise AssertionError("未阻断退化")
    assert list(stored.values())==["SANDBOX","HOLD"]
    assert json.loads(state.read_text())["metrics"]["mrr"]==1
    score=1
    evaluate(False,1)
    assert json.loads(state.read_text())["reason"] is None
    assert list(stored.values())==["SANDBOX","HOLD","SANDBOX"]
    # 复核只接受同项目成功记录，重复替换必须带上预期版本。
    first=next(iter(stored))
    summary=dict(comparisonKey=scope["comparison"](1),suite=call("verify"))
    with patch.dict(scope,record=lambda sql: json.dumps(summary) if first in sql and "project=1 " in sql else "null"):
        scope["freeze"](1,first,"NONE")
        for project,expected in ((1,"NONE"),(2,first)):
            try:scope["freeze"](project,first,expected)
            except ValueError:pass
            else:raise AssertionError("跨项目或旧版本覆盖参照")
    price="1.20001"
    try:evaluate(True,1)
    except SystemExit:pass
    else:raise AssertionError("成本突增应被拦截")
    assert json.loads(state.read_text())["reason"]=="TASK_COST_REGRESSION"
    price="1.20"
    evaluate(False,1)
    assert json.loads(state.read_text())["reason"] is None

    # 1 → 1.20 → 1.44 未超过单轮界限，但必须命中冻结参照。
    price="1.44"
    try:evaluate(True,1)
    except SystemExit:pass
    else:raise AssertionError("慢性退化未阻断")
    current=json.loads(state.read_text())
    assert current["referenceRun"]==first and current["metrics"]["usdPerTask"]=="1.20"
    assert [r["against"] for r in current["reasons"]]==["reference"]
    suite=call("verify")
    suite.update(p95Ms=260,quality=dict(mrr=.95,recall3=1))
    observed=call("replay")["observations"]
    codes=[r["code"] for r in scope["regressions"](current,"changed",suite,observed)]
    assert codes==["INCOMPARABLE"]+["RETRIEVAL_REGRESSION"]*2+["LATENCY_REGRESSION"]*2+["TASK_COST_REGRESSION"]
    price="1.20"
    evaluate(True,1)

    # 新口径采样不能替换既有正式参照，也不能充当上次成功值。
    price="3.00"
    evaluate(True,1,True)
    sampled=json.loads(state.read_text())
    assert sampled["metrics"]["usdPerTask"]=="1.20" and sampled["referenceRun"]==first and sampled["last"]==0
    price="1.20"

    # 断连前尚未写入的旧成功结果不得在新基线上重获资格。旧状态没有完成时间也须兼容。
    for completed in ({},{"completedAt":1}):
        import uuid
        previous=json.loads(state.read_text())
        identifier=str(uuid.uuid4())
        previous["pending"]=dict(run=identifier,decision="SANDBOX",catalog="old",summary={},**completed)
        state.write_text(json.dumps(previous))
        try:evaluate(False,1)
        except SystemExit as exc:assert exc.code==1
        else:raise AssertionError("过期成功结果误获准入")
        current=json.loads(state.read_text())
        assert stored[identifier]=="HOLD" and current["reason"]=="UNCOMMITTED_REVIEW"
        assert current["last"]==completed.get("completedAt",0)
        evaluate(False,1)
        assert json.loads(state.read_text())["reason"] is None

    # 真实探测失败仍须写 HOLD，恢复操作争锁则留待下次，不能命中重建分支。
    unavailable=subprocess.CalledProcessError(1,["status"])
    with patch.dict(scope,call=Mock(side_effect=unavailable)):
        try:
            evaluate(False,1)
        except SystemExit as error:
            assert error.code==1
        else:
            raise AssertionError("服务不可用未被拦截")
    assert json.loads(state.read_text())["reason"]=="STACK_UNAVAILABLE"
    before=state.read_bytes()
    commands=[]
    def contested(*args):
        commands.append(args[-1])
        if args[-1]=="status":
            raise unavailable
        raise scope["StackBusy"]
    with patch.dict(scope,call=contested):
        try:
            evaluate(False,1)
        except scope["StackBusy"]:
            assert commands==["status","recover"] and state.read_bytes()==before
        else:
            raise AssertionError("恢复操作应在争锁时顺延")


def verify_outer_lock(file):
    acquire=scope["acquire"]
    with file.open("a") as other:
        with file.open("a") as owner:
            acquire(owner,"run")
            for action,code in (("tick",0),("run",os.EX_TEMPFAIL)):
                try:acquire(other,action)
                except SystemExit as error:assert error.code==code
                else:raise AssertionError("不能并发启动两次评测")
        acquire(other,"tick")


if __name__=="__main__":
    verify_readiness()
    with tempfile.TemporaryDirectory() as folder,contextlib.redirect_stderr(io.StringIO()):
        verify_outer_lock(Path(folder)/"watch.lock")
        verify(Path(folder))
    print("PASS 只读重试、争锁顺延、评测入库断连、原号查单、到期前去重、清单变化、质量退化和恢复")
