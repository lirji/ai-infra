"""两个创建窗口核对同一完整费用池。冲突、错版和分摊篡改必须回滚。"""
import os
from pathlib import Path
from uuid import uuid4
from private_database import temporary_database
from rollup import Database
from task_value_cases import Value,run
from task_economics import CATEGORIES
from task_pools import convert,distribute,allocate_pools


def pool():
    return dict(poolRef="infra-1",category="INFRA",periodStart=0,periodEnd=100,revision=1,
                previousDigest=None,evidenceRef="book",currency="USD",numerator=1,denominator=1,
                fxRef="usd",sourceNano=14,credits=[dict(lineRef="fix",nano=1,approvalRef="review")],
                excludedNano=2,exclusionRef="ex",driverRef="usage",
                drivers=[dict(taskRef="t42",createdAt=1,units=1),dict(taskRef="other",createdAt=51,units=1)])


def fixture(other):
    c=Value()
    c.setUp()
    key="other" if other else "t42"
    if other:
        w=c.data["window"]
        for row in (c.snapshot["manifest"],w):
            row.update(start=50,end=100)
        for row in w["tasks"]+w["links"]+c.data["outcomes"]:
            row["task"]=key
        w["tasks"][0]["created"]=51
        request=str(uuid4())
        w["links"][0]["request"]=request
        c.data["usage"][0].update(id=request,at=62)
        for row in c.data["outcomes"]:
            row.update(id="x"+row["id"],at=row["at"]+50)
        for event in c.events:
            event.update(taskRef=key,streamRef=key,eventId="x"+event["eventId"],occurredAt=event["occurredAt"]+50)
        c.events[-1]["refs"]["requestId"]=request
    c.spec["finance"]=dict(schema="task-economics/2",revision="r",evidenceRef="ledger",
        currency="USD",coverage=sorted(CATEGORIES),laborNanoPerSecond=1,investmentNano=10,
        qualityRef="paired",qualityPassed=True,lines=[],pools=[pool()],
        cohort=[dict(taskRef=key,stratum="standard",severity="NONE",evidenceRef="case")],
        controls=[dict(stratum="standard",nanoPerTask=100,evidenceRef="control")])
    return c


def verify(sql,first,second):
    sql("create table project(id int primary key,tenant text); insert into project values(1,'alpha')")
    for v in (58,59,60,61,66,68,69,70,72,75,76,78,79,80):
        path,=Path('control/src/main/resources/db/migration').glob(f'V{v}__*.sql')
        sql(path.read_text())
    assert convert(5,1,2)==2 and convert(7,1,2)==4
    assert distribute(1,{"b":1,"a":1,"c":0})==({"a":1,"b":0,"c":0},0)
    costs=first.spec["finance"]
    a=costs["pools"][0]
    b=second.spec["finance"]["pools"][0]
    for edit in (dict(excludedNano=15),dict(denominator=0),dict(numerator=2),
                 dict(drivers=a["drivers"]*2),dict(credits=a["credits"]*2),dict(exclusionRef=None)):
        costs["pools"]=[dict(a,**edit)]
        first.assertRaises((ValueError,TypeError),first.check)
    costs["pools"]=[dict(a,drivers=[dict(d,units=0) for d in a["drivers"]])]
    pending=first.check()
    assert "ALLOCATION_GAP" in pending["reasonCodes"] and pending["roi"] is None and pending["actualNano"] is None
    costs["pools"]=[a]
    fx=dict(a,currency="EUR",numerator=3,denominator=2)
    amounts,_,_=allocate_pools([fx],first.data["window"],{"t42":1},CATEGORIES,{})
    assert amounts["INFRA"]==8
    original=first.prepare()
    assert run(*original,expected=0)["actualNano"]=="25"
    assert sql("select assigned,outstanding from task_pool_balance")=="5|6"
    b["sourceNano"]=15
    second.assertRaises(ValueError,run,*second.prepare(),expected=0)
    assert sql("select count(*) from task_value_snapshot")=="1"
    b["sourceNano"]=14
    b["drivers"].reverse()
    assert run(*second.prepare(),expected=0)["actualNano"]=="26"
    assert sql("select net,excluded,assigned,outstanding from task_pool_balance")=="13|2|11|0"
    assert run(*original,expected=0)["revision"]==1
    for row in (first.snapshot["manifest"],first.data["window"]):
        row["end"]=51
    assert run(*first.prepare(),expected=0)["actualNano"]=="25"
    assert sql("select assigned,outstanding from task_pool_balance")=="11|0"
    for row in (first.snapshot["manifest"],first.data["window"]):
        row["end"]=50
    previous=sql("select fingerprint from task_cost_pool")
    a.update(revision=2,previousDigest="f"*64,sourceNano=19)
    first.assertRaises(ValueError,run,*first.prepare(),expected=1)
    a.update(previousDigest=previous)
    assert run(*first.prepare(),expected=1)["revision"]==2
    assert sql("select count(*) from task_window_pool")=="4"
    assert sql("select count(*) from task_cost_share where revision=1")=="2"
    a.clear()
    a.update(pool())
    assert first.prepare()==original
    assert run(*original,expected=0)["revision"]==1
    sql("update task_cost_share set amount=0 where revision=1")
    first.assertRaisesRegex(ValueError,"TASK_IMPORT_REJECTED",run,*original,expected=0)
    print("PASS shared pool conservation, rounding, currency, missing drivers, conflict rollback and historical binding")


if __name__=="__main__":
    with temporary_database() as private:
        os.environ.update(TASK_DB_PORT=str(private[0]),TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=private[1])
        first,second=fixture(False),fixture(True)
        try:
            verify(Database(private).sql,first,second)
        finally:
            first.doCleanups()
            second.doCleanups()
