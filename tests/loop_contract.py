"""持续集成校验冻结成绩，不读取线上密钥、不调用供应商。"""
import hashlib,json
from pathlib import Path
from quality_gate import FIXED
from narrow_canary import CASES
from holdout import matches
assert len({q for _,q,_ in FIXED})==len(FIXED)==16
digest=hashlib.sha256(json.dumps(FIXED,sort_keys=True).encode()).hexdigest()
for g in json.loads(Path('docs/results/quality-gate.json').read_text()):
    assert g["digest"]==digest and g["total"]==len(FIXED)
    assert g["state"]=="blocked" and min(g["full"],g["mini"])<len(FIXED)*.9
for _,q,a in FIXED:
    assert matches(json.dumps(a),a)
    assert not matches("答案："+str(a),a)
ids=set()
for version in ("before","canary"):
    report=json.loads(Path("nexus-console/extraction-"+version+".json").read_text())
    assert report["restored"] and len(report["rows"])==len(CASES)==10
    for row in report["rows"]:
        assert row["mini"]["model"]=="gpt-4.1-mini" and row["full"]["model"]=="gpt-4.1"
        for route in ("full","mini","auto"):
            r=row[route]
            assert r["correct"] and r["finish"]=="stop" and r["usd"]>0 and r["rid"] not in ids
            ids.add(r["rid"])
record=json.loads(Path("docs/results/server-context.json").read_text())
assert len(record["inputs"])==len(record["usd"])==10 and all(record["correct"])
assert record["coverage"][-3]==record["coverage"][-2] and int(record["coverage"][-1])>int(record["coverage"][-2])
print("Frozen individual cases, route receipts and summary reuse OK")
