"""受控对照入口。自测固定反例，--stdin 接受独立清单与采集结果，只打印聚合分数。"""
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "scripts"))
from retrieval_evidence import evaluate_generations


def fixture():
    span = dict(unit=0,start=0,end=8,page=2,row=4,column=3,key=["A", "42"],sha256="a"*64)
    doc = dict(partition="tenant",doc="private-document",version=3,revision="r3")
    views = dict(active=dict(generation="G1",epoch=1,profile="p"),
                 candidate=dict(generation="G2",epoch=2,profile="p"))
    shared = dict(actor="inspector",queryRef="question",sequence=7)
    artifacts = dict(active="one",candidate="two")
    plan = dict(id="case1",mode="private",partitions=["tenant"],scope=[dict(doc,artifacts=artifacts)],
                gold=dict(doc,ranges=[span]),views=views,**shared)
    rows = {}
    for side, view in views.items():
        hit = dict(doc,generation=view["generation"],shared=False,artifact=artifacts[side],groups=[[deepcopy(span)]])
        rows[side] = dict(shared,view=deepcopy(view),hits=[hit],partial=False,status="OK")
    return [plan], {"case1":rows}


def verify():
    plan, data = fixture()
    good = evaluate_generations(plan,data)
    assert good["active"]["evidenceRecall3"] == good["candidate"]["evidenceMrr"] == 1
    assert "private-document" not in json.dumps(good) and good["productionDecision"] == "HOLD"
    for change in (dict(page=3),dict(column=4),dict(key=["42","A"]),dict(sha256="b"*64),dict(start=1)):
        bad = deepcopy(data)
        candidate = bad["case1"]["candidate"]
        candidate["hits"][0]["groups"][0][0].update(change)
        candidate["evidenceRecall3"] = 1.0
        observed = evaluate_generations(plan,bad)
        assert observed["regressions"] == observed["missing"] == 1
        assert observed["candidate"]["documentRecall3"] == 1 and not observed["candidate"]["evidenceRecall3"]
    for change in (
        lambda p,d: p.clear(), lambda p,d: p[0].update(partitions=[]),
        lambda p,d: p[0].update(scope=[]),lambda p,d: d["active"].update(status="TIMEOUT"),
        lambda p,d: d["candidate"].update(status="DEGRADED"),lambda p,d: d["candidate"].update(partial=True),
        lambda p,d: d["candidate"].update(sequence=8),lambda p,d: d["active"].update(actor="another"),
        lambda p,d: d["active"]["hits"][0].update(shared=True),
        lambda p,d: d["candidate"]["hits"][0].update(generation="G1"),
        lambda p,d: d["candidate"]["hits"][0].update(artifact="one"),
        lambda p,d: d["candidate"]["hits"][0].update(version=2),
        lambda p,d: d["candidate"]["hits"][0].update(partition="public"),
        lambda p,d: p[0].update(mode="mixed")):
        rows, inputs = fixture()
        change(rows,inputs["case1"])
        try:
            evaluate_generations(rows,inputs)
        except ValueError:
            continue
        raise AssertionError("非法对照被接受")
    rows, inputs = fixture()
    row = rows[0]
    row.update(mode="mixed",partitions=["tenant","public"])
    row["scope"].append(dict(row["scope"][0],partition="public"))
    result = inputs["case1"]["candidate"]
    result["hits"].insert(0,dict(result["hits"][0],partition="public",shared=True))
    assert evaluate_generations(rows,inputs)["candidate"]["evidenceMrr"] == .5
    result["hits"] = []
    assert evaluate_generations(rows,inputs)["missing"] == 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--stdin"]:
        try:
            raw = json.load(sys.stdin)
            print(json.dumps(evaluate_generations(raw["manifest"],raw["observations"]),sort_keys=True))
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            sys.exit("对照输入或授权无效")
    else:
        verify()
        if len(sys.argv) == 2:
            report = json.loads(Path(sys.argv[1]).read_text())
            for field in ("manifest","receipt"):
                assert re.fullmatch("[0-9a-f]{64}",report.pop(field))
            # 真实导出为单份文本首位命中，不借用复合键合成样本作为真实证据。
            expected = dict(documentRecall3=1.0,evidenceRecall3=1.0,documentMrr=1.0,evidenceMrr=1.0)
            summary = dict(cases=1,active=expected,candidate=expected,regressions=0,missing=0,productionDecision="HOLD")
            assert json.dumps(report,sort_keys=True)==json.dumps(summary,sort_keys=True)
        print("PASS 逐题双代范围、复合键、私有和混合授权、超时、退化及虚假满分")
