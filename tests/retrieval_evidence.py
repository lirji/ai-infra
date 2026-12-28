"""从标准输入读取脱敏标注，或在 CI 中用同文档冲突样本验证判定逻辑。"""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path("scripts").resolve()))
from retrieval_evidence import evaluate,evidence_order


def verify():
    from edge_capacity import check_latency
    gold=dict(docId="policy",version="2",location=dict(source_page="2",source_table="1"),row=4,contains="7天")
    source=dict(source_page="2",source_table="1",source_row_start="3",source_row_end="5")
    correct=dict(docId="policy",version="2",sourceMetadata=source,text="退款期7天")
    bad=[dict(correct,version="1"),dict(correct,sourceMetadata=dict(source,source_page="3")),
         dict(correct,sourceMetadata=dict(source,source_row_end="3")),dict(correct,text="退款期30天"),
         dict(correct,sourceMetadata={})]
    def metrics(hits):
        return evaluate([dict(allowed=["policy"],gold=gold,hits=hits)])
    assert metrics(bad)["evidenceMRR"]==0
    assert metrics(bad+[correct])["evidenceRecall3"]==0
    assert metrics([bad[0],correct])["evidenceMRR"]==.5
    strict=dict(gold,exact="退款期7天")
    assert evaluate([dict(allowed=["policy"],gold=strict,hits=[dict(correct,text="旧规退款期7天")])])["evidenceMRR"]==0
    for hit in bad:
        assert evidence_order([hit],["policy"])!=evidence_order([correct],["policy"])
    for hit in (dict(correct,docId="other"),dict(correct,shared=True)):
        try:metrics([hit])
        except ValueError:pass
        else:raise AssertionError("越权结果进入评测")
    check_latency([1500]*475+[2000]*25,1)
    for values in ([1]*499,[1]*474+[1500.001]*26):
        try:check_latency(values,2)
        except AssertionError:pass
        else:raise AssertionError("性能门禁未阻断")
    print("PASS 来源定位、错页、旧版、错行、旧条款、权限和逐轮延迟门禁")


if __name__=="__main__":
    if sys.argv[1:]==["--stdin"]:
        print(json.dumps(evaluate(json.load(sys.stdin))))
    else:verify()
