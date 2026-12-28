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


def evaluate_generations(manifest, observations):
    """独立标注与命中分开传入。逐题复算，不读取调用方汇总或采信其排名。"""
    def require(ok):
        if not ok:
            raise ValueError("对照样本不完整、越权或视图不一致")

    def token(value):
        return type(value) is str and 0 < len(value) <= 256 and value.strip() == value

    def integer(value, minimum=0):
        return type(value) is int and value >= minimum

    def proof(entry):
        # 原文摘要覆盖金额与否定词，复合键按列顺序比较，禁止拼接后再分隔。
        import re
        require(set(entry) == {"unit", "start", "end", "page", "row", "column", "key", "sha256"})
        require(integer(entry["unit"]) and integer(entry["start"]) and integer(entry["end"], entry["start"]+1))
        require(all(entry[k] is None or integer(entry[k], 1) for k in ("page", "row", "column")))
        require(type(entry["key"]) is list and all(map(token, entry["key"])))
        require(token(entry["sha256"]) and re.fullmatch("[0-9a-f]{64}", entry["sha256"]))
        return json.dumps(entry, sort_keys=True)

    def identity(row):
        require(all(token(row[k]) for k in ("partition", "doc", "revision")) and integer(row["version"], 1))
        return tuple(row[k] for k in ("partition", "doc", "version", "revision"))

    require(type(manifest) is list and 0 < len(manifest) <= 1000 and type(observations) is dict)
    ids = [case["id"] for case in manifest]
    require(all(map(token, ids)) and len(set(ids)) == len(ids) and set(ids) == set(observations))
    sides = ("active", "candidate")
    ranks = {side: [] for side in sides}
    worse = missing = 0
    for case in manifest:
        require(token(case["actor"]) and token(case["queryRef"]) and integer(case["sequence"]))
        require(type(case["partitions"]) is list and all(map(token, case["partitions"])))
        partitions = set(case["partitions"])
        require(partitions and len(partitions) == len(case["partitions"]))
        require(case["mode"] in ("private", "mixed"))
        if case["mode"] == "private":
            require(len(partitions) == 1 and "public" not in partitions)
        else:
            require("public" in partitions and len(partitions) > 1)
        scope = {identity(row): row for row in case["scope"]}
        require(len(scope) == len(case["scope"]) and {doc[0] for doc in scope} == partitions)
        for doc in scope.values():
            require(set(doc["artifacts"]) == set(sides) and all(token(doc["artifacts"][k]) for k in sides))
            require(doc["artifacts"]["active"] != doc["artifacts"]["candidate"])
        gold = identity(case["gold"])
        require(gold in scope)
        required = {proof(e) for e in case["gold"]["ranges"]}
        require(required and len(required) == len(case["gold"]["ranges"]))
        require(set(case["views"]) == set(sides) and set(observations[case["id"]]) == set(sides))
        for side in sides:
            view = case["views"][side]
            require(token(view["generation"]) and integer(view["epoch"], 1) and token(view["profile"]))
            result = observations[case["id"]][side]
            require(result["status"] == "OK" and result["partial"] is False)
            require(all(result[k] == case[k] for k in ("actor", "queryRef", "sequence")) and integer(result["sequence"]))
            require(result["view"] == view and integer(result["view"]["epoch"], 1))
            require(isinstance(result["hits"], list) and len(result["hits"]) <= 3)
            doc_rank = evidence_rank_value = math.inf
            for rank, hit in enumerate(result["hits"], 1):
                doc = identity(hit)
                require(doc in scope and hit["shared"] is (doc[0] == "public"))
                require(hit["generation"] == view["generation"] and token(hit["artifact"])
                        and hit["artifact"] == scope[doc]["artifacts"][side])
                require(type(hit["groups"]) is list and hit["groups"])
                groups = []
                for group in hit["groups"]:
                    require(type(group) is list and group)
                    groups.append({proof(entry) for entry in group})
                if doc == gold:
                    doc_rank = min(rank, doc_rank)
                    if any(required <= group for group in groups):
                        evidence_rank_value = min(rank, evidence_rank_value)
            ranks[side].append((doc_rank, evidence_rank_value))
        require(case["views"]["active"]["generation"] != case["views"]["candidate"]["generation"])
        worse += any(b > a for a, b in zip(ranks["active"][-1], ranks["candidate"][-1]))
        missing += math.isinf(ranks["candidate"][-1][1])

    def summarize(rows):
        values = {}
        for name, column in zip(("document", "evidence"), zip(*rows)):
            values[name+"Recall3"] = sum(r <= 3 for r in column)/len(rows)
            values[name+"Mrr"] = sum(1/r for r in column)/len(rows)
        return values
    return dict(cases=len(ids), regressions=worse, missing=missing, productionDecision="HOLD",
                **{side: summarize(ranks[side]) for side in sides})
