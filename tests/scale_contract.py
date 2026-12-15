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

# 独立集的原始计量保留在本机。CI 检查公开结果和评分器，禁止在门禁发起推理。
from field_eval import java
for expression in ["System.exit(0)", "x=1", "x/*abc*/", "x;y", "x++"]:
    try:
        java([expression])
    except ValueError:
        continue
    raise AssertionError("非法 Java 输入被接受")
assert all(a==b for a,b in java(["x>y?x:y","Math.max(x,y)"]))
reports=list(Path("docs/results").glob("field-*.json"))
assert reports
for file in reports:
    report=json.loads(file.read_text())
    assert file.stem=="field-"+report["run"] and report["suite"]=="field"
    assert len(report["digest"])==64 and report["cache"]["total"]==1000
    for model in ("gpt-4.1","gpt-4.1-mini"):
        scores=[row for row in report["rows"] if row["model"]==model]
        assert len(scores)==len({r["category"] for r in scores})==8
        assert sum(r["total"] for r in scores)==9000
        for r in scores:
            assert r["total"]==(1500 if r["category"] in ("Java","SQL") else 1000)
            assert 0<=r["correct"]<=r["total"]-r["invalid"]-r["failed"]
            assert r["priced"]*20+r["failed"]==r["total"] and r["usd"]>=0
print("Field reports and Java expression checks OK")
