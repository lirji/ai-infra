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

from billing import payload
from tempfile import TemporaryDirectory
from datetime import datetime,timezone,timedelta
header="project,day,model,kind,currency,usd"
with TemporaryDirectory() as tmp:
    f=Path(tmp)/"invoice.csv"
    good="1,2020-01-01,gpt-4.1,chat,USD,0.000000001"
    f.write_text("\ufeff"+header+"\n"+good)
    assert payload(f)[0][0]["usd"]=="0.000000001"
    tomorrow=(datetime.now(timezone.utc).date()+timedelta(days=1)).isoformat()
    for text in [header+",usd\n"+good+",2",header+"\n"+good+"\n"+good,
        header+"\n"+good.replace("2020-01-01",tomorrow),
        header+"\n"+good.replace("gpt-4.1"," gpt-4.1"),
        header+"\n"+good.replace("2020-01-01","20200101"),
        *(header+"\n"+good.rsplit(",",1)[0]+","+amount for amount in
          ["0.0000000001","-1","1e-9","1_000","NaN","100000000000",""])]:
        f.write_text(text)
        try:payload(f)
        except ValueError:continue
        raise AssertionError("不合规 CSV 通过")
print("invoice CSV field, date and decimal validation OK")

import os
from billing import pull
from unittest.mock import patch
for url in ["http://invalid.test","https://u:pass@invalid.test","https://invalid.test/a?key=value","https://invalid.test/#fragment"]:
    with patch.dict(os.environ,{"NEXUS_INVOICE_URL":url,"NEXUS_INVOICE_TOKEN":"for-test-validation-only"}):
        try:pull()
        except ValueError:continue
        raise AssertionError("不安全地址被接受")

# 模板只导出需要补齐的账单行，不得用预留金额代替供应商账单。
from billing import template_csv,pending
import csv,io,json,contextlib
g=dict(project=1,day="2025-12-15",model="gpt-4.1",requests=4,reason="MISSING_INVOICE",held_usd="0.0258080")
groups=[g,dict(g,reason="OPEN_DAY"),dict(g,reason="CONFLICT")]
with TemporaryDirectory() as tmp:
    path=Path(tmp)/"missing.csv"
    with patch("billing.query",return_value=json.dumps({"pending_groups":groups})),contextlib.redirect_stdout(io.StringIO()):
        pending(path)
        try:pending(path)
        except FileExistsError:pass
        else:raise AssertionError("覆盖已有模板")
    raw=path.read_text()
    assert list(csv.DictReader(io.StringIO(raw)))==[dict(project="1",day=g["day"],model=g["model"],kind="chat",currency="USD",usd="")]
    try:payload(path)
    except ValueError:pass
    else:raise AssertionError("空金额被当成零")
    for model in ["unknown","=SUM(1,2)","+bad","@bad","-bad","bad\nname"]:
        try:template_csv([dict(g,model=model)])
        except ValueError:continue
        raise AssertionError("不安全的模型字段")
print("PASS blank invoice template, isolated fields and no overwrite")

from billing_alerts import current,summarize
from datetime import date
today=date(2026,1,3)
row=dict(span="day",period="2026-01-02",exceptions=2,missing_invoice=1,differences=1,unresolved=6)
excluded=[dict(row,span="week"),dict(row,span="month"),dict(row,period="2026-01-03")]
assert summarize(dict(periods=excluded),today)["status"]=="ok"
assert summarize(dict(periods=[row]+excluded),today)==dict(status="review",groups=2,missing_invoice=1,differences=1,unresolved=6)
with TemporaryDirectory() as root:
    p=Path(root)/"report"
    p.write_text('{"periods":[]}')
    assert current(p)==dict(status="ok",groups=0,missing_invoice=0,differences=0,unresolved=0)
    os.utime(p,(1,1))
    assert current(p)["status"]=="stale"
print("PASS closed UTC day alerts, no double counting, stale snapshot")
