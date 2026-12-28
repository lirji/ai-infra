"""仅校验固定合成语料的双代混排结果。不得据此推断真实业务质量。"""
import re
from chunking_v9_physical import CHECKS, exact, load, negative

SAMPLES = [(103, "RRF"), (106, "WEIGHTED_MAX"), (107, "RRF")]
PERFECT = dict(documentRecall3=1.0, evidenceRecall3=1.0, documentMrr=1.0, evidenceMrr=1.0)


def fixture():
    return [dict(sequence=seq, strategy=strategy,
                 coverage={f"{side}_{channel}": len(CHECKS[seq]) for side in ["active", "candidate"]
                           for channel in ["vector", "es"]},
                 result=dict(manifest=str(i) * 64, receipt=str(i+4) * 64, cases=len(CHECKS[seq]),
                             active=PERFECT.copy(), candidate=PERFECT.copy(),
                             regressions=0, missing=0, productionDecision="HOLD"))
            for i, (seq, strategy) in enumerate(SAMPLES, 1)]


def verify(rows):
    if type(rows) is not list or len(rows) != len(SAMPLES):
        raise ValueError("混排水位缺失")
    seen = set()
    for row, expected in zip(rows, fixture()):
        if type(row) is not dict or type(row.get("result")) is not dict:
            raise ValueError("缺少混排结果")
        for name in ["manifest", "receipt"]:
            digest = row["result"].get(name)
            if type(digest) is not str or not re.fullmatch("[a-f0-9]{64}", digest) or digest in seen:
                raise ValueError("混排审批或回执无效")
            seen.add(digest)
            expected["result"][name] = digest
        exact(row, expected)


def main():
    rows = load(fixture)
    verify(rows)
    negative(verify, rows, [
        lambda r: r.pop(), lambda r: r.reverse(), lambda r: r[0].update(strategy="WEIGHTED_MAX"),
        lambda r: r[2]["coverage"].update(candidate_es=0),
        lambda r: r[0]["result"].update(manifest=r[1]["result"]["manifest"]),
        lambda r: r[2]["result"].update(receipt="bad"), lambda r: r[1].update(query="x"),
        lambda r: r[2]["result"].update(cases=True), lambda r: r[1]["result"].update(missing=1),
        lambda r: r[0]["result"].update(regressions=1), lambda r: r[0]["result"].update(productionDecision="GO"),
        lambda r: r[2]["result"]["candidate"].update(evidenceRecall3=0.0),
        lambda r: r[1]["result"]["active"].update(documentMrr=0.5),
    ])
    print("PASS 两种混排、3 个水位、5 组证据真值及 13 个反例")


if __name__ == "__main__":
    main()
