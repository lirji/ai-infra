"""独立标注约束，重复原文不等同于相同证据。"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from chunking_v9 import evaluate

doc = dict(partition="A", generation="G1", docId="x", version="3", revision="r3", artifact="a3")
rule = dict(page=1, unit="s1", text="可退。", **{"from": 0, "to": 3})
exception = dict(page=2, unit="s2", text="定制品除外。", **{"from": 0, "to": 6})
gold = dict(doc, ranges=[rule, exception])
match = dict(gold, quality="EXACT")
case = dict(allowed=[doc], status="OK", hits=[match], gold=gold)
assert evaluate([case])["recall3"] == 1
for bad in [dict(match, ranges=[rule]), dict(match, quality="COARSE"),
            dict(match, ranges=[rule, dict(exception, page=3)]),
            dict(match, ranges=[dict(rule, row=2), exception])]:
    assert evaluate([dict(case, hits=[bad])])["missing"] == 1
    assert evaluate([dict(case, hits=[bad, match])])["mrr"] == .5
for cases in [[], [dict(case, status="TIMEOUT")], [dict(case, allowed=[])],
              [dict(case, allowed=[doc, dict(doc, generation="G2")])],
              *[[dict(case, hits=[match, dict(match, **{field: "wrong"})])] for field in doc],
              [dict(case, hits=[dict(match, ranges=[dict(rule, to=2)])])]]:
    try:
        evaluate(cases)
    except ValueError:
        continue
    raise AssertionError("无效证据被接受")
print("PASS 分区代次、授权、逐句范围和限制条款")
