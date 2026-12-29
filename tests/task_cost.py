"""业务解决成本独立核算，使用同号跨租户、跨日合成数据。"""
from decimal import Decimal
import sys
import uuid
sys.path.insert(0,"scripts")
from task_cost import reconcile

tasks,links,events,bills=[],[],[],[]
window=dict(schema="task-outcome/1",source="orders",basis="simulated",start=0,end=86400,cutoff=90000,tasks=tasks,links=links)
for i in range(4):
    key=dict(tenant=str(i),app="support",task="same")
    tasks.append(dict(key,created=1,project=i+1))
    for v,status in enumerate(("OPEN","SOLVED" if i<2 else "UNSOLVED"),1):
        events.append(dict(key,source="orders",id=str(uuid.uuid4()),evidence="fixture",version=v,at=v,status=status))
    req=str(uuid.uuid4())
    links.append(dict(key,request=req,attempt=1))
    bills.append(dict(id=req,project=i+1,at=86401,nanoUsd=1500000,evidence="fixture",basis="simulated"))
result=reconcile(window,events,bills)
assert Decimal(result["usdPerSolved"])==Decimal(".003") and result["aiSolved"]==2
assert reconcile(window,events+events,bills+bills)["knownUsd"]==result["knownUsd"]
assert reconcile(window,events,bills[:-1])["usdPerSolved"] is None
assert reconcile(window,events+[dict(events[1],id="again",status="REOPENED",version=3)],bills)["decision"]=="HOLD"
assert reconcile(window,[dict(e,status="UNSOLVED") if e["version"]==2 else e for e in events],bills)["usdPerSolved"] is None
for bad,charges in ((events+[dict(events[1],status="UNSOLVED")],bills),(events[1:],bills),
                    (events,bills+[dict(bills[0],nanoUsd=1)]),(events,[dict(bills[0],project=2)])):
    try:reconcile(window,bad,charges)
    except ValueError:pass
    else:raise AssertionError("应拒绝不一致数据")
links.append(dict(links[0],request=str(uuid.uuid4()),attempt=2))
bills.append(dict(bills[0],id=links[-1]["request"],nanoUsd=18000000))
result=reconcile(window,events,bills)
assert Decimal(result["usdPerTask"])==Decimal(".006") and Decimal(result["usdPerSolved"])==Decimal(".012")
print("PASS independent business outcomes, retries, late bills, conflicts and reopen")
