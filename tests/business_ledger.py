"""核对跨租户、跨 UTC 日、账单重复、未知结果、错配和延迟回执。"""
import hashlib
import json
import pathlib
import sys
import tempfile
import uuid
from unittest.mock import patch
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]/"scripts"))
from business_ledger import read_events, reconcile, collect, recover

def check():
    request, key = str(uuid.uuid4()), str(uuid.uuid4())
    tenant = hashlib.sha256(b"t").hexdigest()
    event = dict(key=key, request=request, tenant=tenant, user="3"*64, run="4"*64,
                 app="chat", step="query", at=86399999, project=11, revision=1,
                 model="gpt-4.1", outcome="SUCCEEDED", input=2, output=3, delivered=True)
    row = dict(id=request, project=11, revision=1, model="gpt-4.1", outcome="SUCCEEDED",
               input_tokens=2, output_tokens=3, estimated_usd="0.000010")
    other = dict(event, key=str(uuid.uuid4()), request=str(uuid.uuid4()), at=86400000,app="agentscope")
    report = reconcile([event,other],[row,dict(row,id=other["request"])])
    assert report["decision"]=="REVIEW" and Decimal(report["usd"])==Decimal("0.000020")
    assert [r["utc"] for r in report["groups"]]==["1970-01-01","1970-01-02"]
    task, = report["tasks"]
    assert task["apps"]==["chat","agentscope"] and task["calls"]==2 and task["usd"]==report["usd"]
    assert len(reconcile([event,dict(other,tenant="9"*64)],[row,dict(row,id=other["request"])])["tasks"])==2
    for events,usage in (([dict(event,revision=True)],[row]),([dict(event,input=True)],[dict(row,input_tokens=1)]),
                         ([event,event],[row]),([event],[]),([event],[row,row]),
                         ([event],[dict(row,estimated_usd="NaN")]),([event],[dict(row,input_tokens=1)]),
                         ([event],[dict(row,project=4)]),([event],[dict(row,model="other")]),
                         ([event],[dict(row,outcome="UNKNOWN")]),([event],[row,dict(row,id=other["request"])])):
        try: reconcile(events,usage)
        except (ValueError,ArithmeticError): continue
        raise AssertionError("错误对账证据被接受")
    with tempfile.TemporaryDirectory() as tmp:
        folder = pathlib.Path(tmp)
        (folder/(key+".json")).write_text(json.dumps(event))
        assert read_events(folder)==[event]
        bindings=folder/"roles"
        bindings.write_text("wrong\t11\tother\nt\t11\tdefault\nt\t11\toriginal\tquery\n")
        pending=dict(event, delivered=False, outcome="UNCONFIRMED")
        del pending["request"]
        with patch("business_ledger.get",return_value=dict(row,request=request)) as get:
            resolved=recover(pending,"http://127.0.0.1/v1",bindings)
            assert get.call_args.args[2]["Authorization"]=="Bearer original"
            assert get.call_args.args[2]["Idempotency-Key"]==key
        with patch("business_ledger.get",return_value={"usage":[row]}):
            actual=collect([resolved],"http://127.0.0.1","test")
            assert reconcile([resolved],actual)["decision"]=="HOLD"
    print("PASS 跨日计量、原项目查单、未交付保留、账单错配与重复拒绝")

if __name__=="__main__": check()
