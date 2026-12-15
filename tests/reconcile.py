import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from reconcile import compare
from decimal import Decimal
a=dict(day="2026-12-15",project=1,kind="chat",currency="USD",model="gpt-4.1")
l=dict(a,request_id="a",estimated_usd="0.001")
bill=dict(a,usd="0.001")
assert list(compare([l],[bill]))[0]["status"]=="matched"
assert list(compare([l],[dict(bill,usd="0.0011")]))[0]["delta"]==Decimal("0.0001")
assert list(compare([l],[]))[0]["invoiced"] is None
assert list(compare([dict(l,estimated_usd=None,held_usd="1")],[bill]))[0]["delta"] is None
assert len(list(compare([l],[dict(bill,project=2)])))==2
assert len(list(compare([l,dict(l,kind="embedding")],[bill])))==2
for rows,invoice in [([l,l],[bill]),([l],[bill,bill]),([l],[dict(bill,usd="NaN")])]:
    try:list(compare(rows,invoice))
    except ValueError:continue
    raise AssertionError("错误账单被接受")
print("reconciliation OK")
