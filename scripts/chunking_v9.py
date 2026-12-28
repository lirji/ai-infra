"""核对受控导出的逐句组与授权视图。只输出聚合指标，不回显业务值。"""
import json
import sys
import re


def identity(value):
    fields = tuple(value[key] for key in ("partition", "generation", "docId", "version", "revision", "artifact"))
    if not all(isinstance(field, str) and field.strip() for field in fields):
        raise ValueError("来源身份不完整")
    return fields


def evidence(group):
    ranges = group["ranges"]
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 64:
        raise ValueError("引用范围数量异常")
    for span in ranges:
        if not isinstance(span["unit"], str) or not span["unit"].strip():
            raise ValueError("缺少原文单元")
        start, end = span["from"], span["to"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise ValueError("引用位置无效")
        text = span["text"]
        if not isinstance(text, str) or len(text.encode("utf-16-le")) != 2 * (end - start):
            raise ValueError("原文与位置长度不符")
        for field in ("page", "paragraph", "row", "column", "lineStart", "lineEnd", "table"):
            if field in span and (type(span[field]) is not int or span[field] <= 0):
                raise ValueError("物理位置无效")
    # 完整有序组包含例外、单位和复合键的原文范围，单独命中主句不计分。
    return identity(group), json.dumps(ranges, sort_keys=True, allow_nan=False)


def archive_hits(exports, allowed):
    """核对平台目录读回结果。授权清单与真实命中分别输入，禁止从命中生成期望。"""
    if not isinstance(exports, list):
        raise ValueError("缺少归档结果")
    profiles = {}
    for item in allowed:
        profile = item["profile"]
        if not isinstance(profile, str) or not re.fullmatch(r"[a-f0-9]{64}", profile):
            raise ValueError("规格无效")
        key = identity(item)
        if profiles.setdefault(key[:2], profile) != profile:
            raise ValueError("同代规格冲突")
    permitted = {identity(item) for item in allowed}
    for result in exports:
        origin = result["identity"]
        selected = result["selection"]
        if type(origin["version"]) is not int or origin["version"] < 1:
            raise ValueError("无效业务版本")
        doc = dict(partition=origin["partition"], generation=origin["generation"],
                   docId=origin["document"], version=str(origin["version"]),
                   revision=origin["revision"], artifact=origin["artifact"])
        key = identity(doc)
        if key not in permitted or profiles[key[:2]] != origin["profile"]:
            raise ValueError("投影越界")
        if selected["partial"] is not False or not isinstance(selected["groups"], list):
            raise ValueError("归档评测要求完整响应")
        seen = set()
        for group in selected["groups"]:
            number = group["id"]
            if type(number) is not int or number < 0 or number in seen:
                raise ValueError("证据组号无效")
            seen.add(number)
            spans = []
            for entry in group["entries"]:
                unit = entry["unit"]
                loc = entry["location"]
                if type(unit) is not int or unit < 0 or not isinstance(loc, dict):
                    raise ValueError("来源单元无效")
                if loc.get("ocrChars") not in (0, None) or loc.get("extractionMethod") not in (None, "native"):
                    raise ValueError("未核实的识别结果")
                span = {"unit": str(unit), "from": entry["from"], "to": entry["to"], "text": entry["text"]}
                for field in ("page", "paragraph", "sheet", "table", "lineStart", "lineEnd"):
                    if loc.get(field) is not None:
                        span[field] = loc[field]
                for field in ("row", "column"):
                    if entry.get(field) is not None:
                        span[field] = entry[field]
                spans.append(span)
            yield dict(doc, ranges=spans, quality="EXACT")


def evaluate(cases):
    ranks = []
    for case in cases:
        if case.get("status") != "OK" or ("hits" in case) == ("archives" in case):
            raise ValueError("未完成的请求不能计分")
        allowed = {}
        generations = {}
        for item in case["allowed"]:
            key = identity(item)
            partition, generation, document = key[:3]
            if generations.setdefault(partition, generation) != generation:
                raise ValueError("分区混代")
            if allowed.setdefault((partition, document), key) != key:
                raise ValueError("文档身份冲突")
        valid = set(allowed.values())
        gold = evidence(case["gold"])
        if gold[0] not in valid:
            raise ValueError("标注越界")
        rank = None
        if "archives" in case:
            hits = archive_hits(case["archives"], case["allowed"])
        else:
            hits = case["hits"]
            if not isinstance(hits, list):
                raise ValueError("无效命中列表")
        for pos, hit in enumerate(hits, 1):
            if identity(hit) not in valid:
                raise ValueError("未知投影或未授权命中")
            if hit.get("quality") != "EXACT":
                continue
            if evidence(hit) == gold and rank is None:
                rank = pos
        ranks.append(rank)
    if not ranks:
        raise ValueError("评测集为空")
    return dict(cases=len(ranks), missing=ranks.count(None),
                recall3=sum(r is not None and r <= 3 for r in ranks)/len(ranks),
                mrr=sum(1/r for r in ranks if r)/len(ranks))


if __name__ == "__main__":
    try:
        report = evaluate(json.load(sys.stdin))
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        sys.exit("输入、授权或来源核验失败")
    print(json.dumps(report))
    sys.exit(int(report["missing"] > 0))
