"""仅比较同一制品、数据集和拓扑的两份本机引擎实测。"""
import json,math,re,statistics,sys
from pathlib import Path

def summarize(report):
    rows=report["raw"]
    if (not report["before"] or not report["after"] or report["engine_version"] in ("","unknown")
        or not re.fullmatch("[a-f0-9]{64}",report["artifact"]) or not report["quality_gate"]):
        raise ValueError("缺设备、版本、权重或质量证据")
    if len(rows)<12 or sum(x["correct"] is True for x in rows)<.95*len(rows):
        raise ValueError("样本或正确率不足")
    for i,x in enumerate(rows):
        if (x["index"]!=i or x["prefix"] is not (i%2==0)
            or not 0<x["first_ms"]<=x["total_ms"]<math.inf):
            raise ValueError("请求序列或计时异常")
    if not 0<report["rps"]<math.inf:raise ValueError("吞吐无效")
    def latency(prefix):
        return statistics.median(x["first_ms"] for x in rows if x["prefix"]==prefix)
    return dict(engine=report["engine"],version=report["engine_version"],rps=report["rps"],
        prefix_first_ms=latency(True),short_first_ms=latency(False),
        p95_ms=sorted(x["total_ms"] for x in rows)[math.ceil(.95*len(rows))-1])

def compare(a,b):
    if {a["engine"],b["engine"]}!={"vllm","sglang"}:raise ValueError("需要两个不同的真实引擎")
    for k in ("artifact","dataset","tp","pp","parallel","precision","kv_bytes"):
        if a[k]!=b[k]:raise ValueError("实验条件不同 "+k)
    if len(a["raw"])!=len(b["raw"]):raise ValueError("样本数量不一致")
    def devices(lines):
        return sorted(tuple(x.strip() for x in line.split(",")[1::2]) for line in lines)
    results=[summarize(a),summarize(b)]
    if any(devices(r[k])!=devices(a["before"]) for r in [a,b] for k in ("before","after")):
        raise ValueError("显卡型号、总显存或驱动不同")
    return results

if __name__=="__main__":
    print(json.dumps(compare(*(json.loads(Path(p).read_text()) for p in sys.argv[1:])),indent=2))
