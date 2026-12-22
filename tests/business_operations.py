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
