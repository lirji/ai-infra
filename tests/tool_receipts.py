import sys
sys.path.insert(0,"scripts")
from tool_receipts import audit

op=dict(operationRef="o",taskRef="t",tool="refund",version="1",bindingDigest="a"*64,authRevision=8)
spec=dict(tool="refund",version="1",effectClass="WRITE",source="agent",queryable=True)
plan=dict(schema="tool-manifest/1",tools=[spec],operations=[op])
rows=[dict(op,schema="tool-observation/1",source="agent",eventId=str(i),sequence=i,effectClass="WRITE",
           state=s,durationUs=1,traceRef="tr",confirmationRef="confirmed" if i>=2 else None,
           resultRef="receipt" if i==5 else None)
      for i,s in enumerate(("PROPOSED","CONFIRMED","DISPATCHED","UNKNOWN","SUCCEEDED"),1)]
domain=dict(operationRef="o",resultRef="receipt",bindingDigest=op["bindingDigest"],state="SUCCEEDED",writes=1)
assert audit(plan,rows[:-1],[])["unknown"]==1
assert audit(plan,rows+rows,[domain])["writes"]==1
assert audit(plan,rows,[])["decision"]=="HOLD"
for changes,bills in ((rows[:3],[dict(domain,state="DISPATCHED",resultRef=None,writes=0)]),(rows+[dict(rows[1],confirmationRef="other")],[domain]),
        (rows[:-1]+[dict(rows[-1],state="DISPATCHED",resultRef=None)],[]),
        (rows[:2]+[dict(rows[2],authRevision=9)],[]),
        (rows[:1]+[dict(rows[2],sequence=2)],[]),
        (rows+[dict(rows[3],eventId="new")],[]),
        (rows,[dict(domain,writes=2)]),(rows,[dict(domain,bindingDigest="b"*64)])):
    try:audit(plan,changes,bills)
    except ValueError:pass
    else:raise AssertionError("工具事件异常应阻断")
print("PASS unknown query-only, duplicate confirmation, stale auth and domain effects")

from agent_plan import inspect
from v9_evaluation import digest

node = dict(id="o", requires=[], tool="refund", version="1", effectClass="WRITE", inputRef="order",
            outputSchema="receipt", limit=20)
run = dict(runRef="r", taskRef="t", planRevision=1, deadline=100, maxSteps=12, maxReplans=1,
           budgetRef="b", nodes=[node])
cp = dict(runRef="r", taskRef="t", planDigest=digest(run), planRevision=1, authRevision=8, budgetRef="b",
          remainingNano=50, leaseEpoch=1, currentEpoch=1, leaseUntil=80, initialRef="order",
          approved={"o":dict(node, bindingDigest=op["bindingDigest"])}, replans=1, spentNano=20, reservedNano=10, capNano=60)
assert inspect(run, cp, plan, [], [], 1)["review"] == ["o"]
assert inspect(run, dict(cp, spentNano=40), plan, [], [], 1)["action"] == "BUDGET_HOLD"
for length in (3,4,5):
    result = inspect(run, cp, plan, rows[:length], [], 1)
    assert result["action"] == "LOOKUP_ONLY" and not result["review"] and result["lookup"] == ["o"]
assert inspect(run, cp, plan, rows, [domain], 1)["action"] == "COMPLETE"
for patch in (dict(authRevision=9),dict(currentEpoch=2),dict(leaseUntil=1),dict(replans=2),dict(planDigest="bad")):
    try:inspect(run, dict(cp, **patch), plan, [], [], 1)
    except ValueError:pass
    else:raise AssertionError("过期恢复或未授权计划")
print("PASS plan review, stale lease, retained reservations, domain query only")

# 验证真正的双节点环和重复终态，冻结摘要随每个合法结构变化重算。
def two_steps(cyclic=False):
    first=dict(node,requires=["b"],inputRef="b") if cyclic else node
    second=dict(node,id="b",requires=["o"],inputRef="o")
    two=dict(run,nodes=[first,second])
    other=dict(op,operationRef="b",bindingDigest="b"*64)
    manifest=dict(plan,operations=[op,other])
    approved={n["id"]:dict(n,bindingDigest=o["bindingDigest"],inputSchema="receipt")
              for n,o in zip(two["nodes"],manifest["operations"])}
    snapshot=dict(cp,planDigest=digest(two),approved=approved,spentNano=0,reservedNano=0)
    return two,snapshot,manifest


try:
    inspect(*two_steps(True),[],[],1)
except ValueError:
    pass
else:
    raise AssertionError("循环必须拒绝")
two,snapshot,manifest=two_steps()
assert inspect(two,dict(snapshot,remainingNano=39),manifest,[],[],1)["action"]=="BUDGET_HOLD"
other=manifest["operations"][1]
history=rows+[dict(r,**other,eventId="b"+r["eventId"],confirmationRef="second" if r["confirmationRef"] else None)
              for r in rows]
receipts=[domain,dict(domain,operationRef="b",bindingDigest=other["bindingDigest"])]
assert inspect(two,snapshot,manifest,history,receipts,1)["action"]=="WAIT_HUMAN"
history[-1]["resultRef"]=receipts[-1]["resultRef"]="another"
assert inspect(two,snapshot,manifest,history,receipts,1)["action"]=="COMPLETE"
