"""只读比较检索结果与独立标注。输出聚合指标，不输出问题、正文、文档标识或权限集合。"""
import hashlib
import json
import math


def evidence_order(hits, allowed):
    """冷热对照固定文档、版本、片段、位置和原文，不因浮点分数舍入误报。"""
    result=[]
    for hit in hits:
        if hit["docId"] not in allowed or hit.get("shared") or not hit.get("text","").strip():
            raise ValueError("命中越界或未返回证据正文")
        content=hashlib.sha256(hit["text"].encode()).hexdigest()
        result.append((hit["docId"],hit.get("version"),hit.get("index"),hit.get("sourceMetadata"),content))
    return result


def evidence_rank(hits, gold):
    """标注行须落在闭区间，只有给出定位或原文片段的标注才可作为证据级命中。"""
    location=gold.get("location",{})
    marker=gold.get("contains","")
    row=gold.get("row")
    exact=gold.get("exact")
    if exact is not None and not exact.strip():raise ValueError("精确原文不能为空")
    if not gold.get("docId") or not (location or exact or marker.strip() or row is not None):
        raise ValueError("缺少独立证据标注")
    for rank,hit in enumerate(hits,1):
        if hit["docId"]!=gold["docId"] or marker not in hit["text"]:continue
        if exact is not None and hit["text"]!=exact:continue
        if "version" in gold and hit.get("version")!=gold["version"]:continue
        meta=hit.get("sourceMetadata") or {}
        if any(not value or meta.get(key)!=value for key,value in location.items()):continue
        if row is not None and not (0<int(meta.get("source_row_start",0))<=row<=int(meta.get("source_row_end",0))):continue
        return rank
    return math.inf


def evaluate(cases):
    ranks=[]
    for case in cases:
        allowed=set(case["allowed"])
        if case["gold"]["docId"] not in allowed:raise ValueError("标注不在授权范围")
        evidence_order(case["hits"],allowed)
        ranks.append(evidence_rank(case["hits"],case["gold"]))
    if not ranks:raise ValueError("评测集为空")
    return dict(cases=len(ranks),evidenceMRR=round(sum(1/r for r in ranks)/len(ranks),5),
                evidenceRecall3=sum(r<=3 for r in ranks)/len(ranks))
