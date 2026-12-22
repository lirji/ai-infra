"""定时任务失联与退化验证，禁止调用 Docker 或真实模型。"""
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile

sys.path.insert(0,str(Path("scripts").resolve()))
evaluate=runpy.run_path("scripts/business-watch")["evaluate"]
scope=evaluate.__globals__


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
    import os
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
    price="1.20001"
    try:evaluate(True,1)
    except SystemExit:pass
    else:raise AssertionError("成本突增应被拦截")
    assert json.loads(state.read_text())["reason"]=="TASK_COST_REGRESSION"
    price="1.20"
    evaluate(False,1)
    assert json.loads(state.read_text())["reason"] is None


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder,contextlib.redirect_stderr(io.StringIO()):
        verify(Path(folder))
    print("PASS 评测入库断连、原号查单、到期前去重、清单变化、质量退化和恢复")
