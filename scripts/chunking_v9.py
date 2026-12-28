"""核对受控导出的逐句组与授权视图。只输出聚合指标，不回显业务值。"""
import json
import sys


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
        for field in ("page", "paragraph", "row", "column"):
            if field in span and (type(span[field]) is not int or span[field] <= 0):
                raise ValueError("物理位置无效")
    # 完整有序组包含例外、单位和复合键的原文范围，单独命中主句不计分。
    return identity(group), json.dumps(ranges, sort_keys=True, allow_nan=False)


def evaluate(cases):
    ranks = []
    for case in cases:
        if case.get("status") != "OK" or not isinstance(case["hits"], list):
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
        for pos, hit in enumerate(case["hits"], 1):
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
