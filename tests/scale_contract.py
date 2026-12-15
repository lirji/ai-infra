"""不调用供应商，校验题库分包、冻结报告和成本字段约束。"""
import json
from pathlib import Path
from scale_eval import frozen,packs,VERSION

raw,digest=frozen()
assert digest==VERSION
rows=json.loads(raw)
groups=list(packs(rows))
assert len(groups)==450 and sorted(i for _,ids,_ in groups for i in ids)==list(range(9000))
assert sum(r["answer"] for r in rows[9000:])==500
files=list(Path("docs/results").glob("scale-*.json"))
assert files
for file in files:
    report=json.loads(file.read_text())
    assert report["digest"]==digest and file.stem=="scale-"+report["run"]
    expected={(group,model):sum(20 for g,_,_ in groups if group==g)
              for group in set(g for g,_,_ in groups) for model in ("gpt-4.1","gpt-4.1-mini")}
    for row in report["rows"]:
        total=expected.pop((row["category"],row["model"]))
        assert row["total"]==total and 0<=row["correct"]<=total-row["failed"]-row["invalid"]
        assert 0<=row["priced"]*20<=total and row["usd"]>=0 and row["p95"]>=0
    assert not expected and report["cache"]["total"]==1000
print("10,000 cases and paired model reports OK")
