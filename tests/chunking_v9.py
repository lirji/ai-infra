"""独立标注约束，重复原文不等同于相同证据。"""
from pathlib import Path
import sys
import json
from copy import deepcopy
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

# 固定合成输入的独立标注。传文件时验证跨仓库真实的 Java 读回对象。

profile = "ee60cd26bd1626bd76a277568e526a38f6c5e17cd2eebeb28afd53149621b554"
expected = dict(partition="A", generation="G1", docId="policy", version="1", revision="r1",
                artifact="a1", profile=profile)
source = dict(unit="0", lineStart=1, lineEnd=1)
spans = [dict(source, text="七天内可退。", **{"from": 0, "to": 6}),
         dict(source, text="定制品除外。", **{"from": 6, "to": 12})]
if len(sys.argv) == 2:
    archive = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
elif len(sys.argv) == 1:
    archive = dict(identity=dict(partition="A", generation="G1", document="policy", version=1,
                                 revision="r1", artifact="a1", profile=profile),
                   selection=dict(partial=False, groups=[dict(id=0, entries=[
                       dict(unit=0, text="七天内可退。", location=dict(lineStart=1, lineEnd=1), **{"from": 0, "to": 6}),
                       dict(unit=0, text="定制品除外。", location=dict(lineStart=1, lineEnd=1), **{"from": 6, "to": 12})
                   ])]))
else:
    raise SystemExit("只接受一份合成归档样本")

proof = dict(status="OK", allowed=[expected], gold=dict(expected, ranges=spans), archives=[archive])
assert evaluate([proof])["recall3"] == 1
missing = deepcopy(proof)
missing["archives"][0]["selection"]["groups"][0]["entries"].pop()
assert evaluate([missing])["missing"] == 1
for invalid in (dict(archive, identity=dict(archive["identity"], profile="2"*64)),
                dict(archive, identity=dict(archive["identity"], artifact="a2")),
                dict(archive, selection=dict(archive["selection"], partial=True))):
    try:
        evaluate([dict(proof, archives=[archive, invalid])])
    except ValueError:
        continue
    raise AssertionError("无效归档被接受")
print("PASS 归档规格、完整性和原文范围")
