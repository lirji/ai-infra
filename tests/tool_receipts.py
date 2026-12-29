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
for changes,bills in ((rows+[dict(rows[1],confirmationRef="other")],[domain]),
        (rows[:-1]+[dict(rows[-1],state="DISPATCHED",resultRef=None)],[]),
        (rows[:2]+[dict(rows[2],authRevision=9)],[]),
        (rows[:1]+[dict(rows[2],sequence=2)],[]),
        (rows+[dict(rows[3],eventId="new")],[]),
        (rows,[dict(domain,writes=2)]),(rows,[dict(domain,bindingDigest="b"*64)])):
    try:audit(plan,changes,bills)
    except ValueError:pass
    else:raise AssertionError("工具事件异常应阻断")
print("PASS unknown query-only, duplicate confirmation, stale auth and domain effects")
