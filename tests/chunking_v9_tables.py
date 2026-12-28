"""固定报价表的独立标注。只核对列号、UTF-16 区间、合并锚点和装箱结果。"""
from collections import Counter
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import sys


def labels():
    matrix = [[item, plant, vendor, month, str(i), "现货"]
              for i, (item, plant, vendor, month) in enumerate(product(
                  ("0007", "0008"), ("上海", "北京"), ("甲", "乙", "丙"), ("2026-01", "2026-02")), 2)]
    quote = [["0007", "上海", "甲", "2026-01", "100.00", "现货"],
             ["0007", "北京", "甲", "2026-01", "120.00", "说明，含逗号,换行\n😃" * 12],
             ["0007", "上海", "乙", "2026-01", "95.00", "现货"]]
    duplicate = matrix + [["0007", "上海", "甲", "2026-01", "999", "现货"]]
    missing = deepcopy(matrix)
    missing[-1][3] = ""
    return {
        "matrix": ("INFERRED", "OK", matrix),
        "quote": ("DECLARED", "OK", quote),
        "small": ("LOCATOR", "KEY_TOO_FEW_ROWS", quote),
        "duplicate": ("LOCATOR", "KEY_COLLISION", duplicate),
        "missing": ("LOCATOR", "KEY_INCOMPLETE", missing),
        "conflict": ("REVIEW", "KEY_COLLISION", []),
        "invalid": ("REVIEW", "KEY_INCOMPLETE", []),
    }


def size(value):
    return len(value.encode("utf-16-le")) // 2


def span(unit, text):
    return {"unit": unit, "from": 0, "to": size(text)}


def expected(mode, reason, rows):
    keys = [0, 1, 2, 3] if mode in ("DECLARED", "INFERRED") else []
    headers = ["物料", "供货", "", "报价", "", "", "编码", "工厂", "供应商", "生效日期", "单价（元/件）", "说明"]
    groups = []
    for r, row in enumerate(rows, 2):
        for col in range(len(keys), 6):
            cols = keys + [col]
            anchors = sorted({[0, 1, 1, 3, 3, 3][c] for c in cols})
            prefix = [span(i, headers[i]) for i in anchors + [6+c for c in cols]]
            prefix.extend(span(6*r+c, row[c]) for c in keys)
            groups.append((prefix, 6*r+col, row[col]))
    return dict(mode=mode, columns=keys, reason=reason), groups


def verify(actual):
    counts = Counter()
    gold = labels()
    assert actual.keys() == gold.keys()
    for name, args in gold.items():
        plan, groups = expected(*args)
        result = actual[name]
        assert result["plan"] == plan
        counts[plan["mode"]] += 1
        parts = iter(result["fragments"])
        for prefix, unit, text in groups:
            boundaries = {0}
            position = 0
            for char in text:
                position += size(char)
                boundaries.add(position)
            offset = 0
            while True:
                part = next(parts, None)
                assert part is not None and part[:len(prefix)] == prefix
                counts["fragments"] += 1
                if not text:
                    assert part == prefix
                    break
                assert len(part) == len(prefix)+1
                value = part[-1]
                assert value["unit"] == unit and value["from"] == offset
                assert type(value["to"]) is int and value["to"] in boundaries and value["to"] > offset
                offset = value["to"]
                if offset == position:
                    break
            counts["fields"] += 1
        assert list(parts) == []
    return counts


def exercise():
    if len(sys.argv) == 2:
        data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    elif len(sys.argv) == 1:
        data = {}
        for name, args in labels().items():
            plan, groups = expected(*args)
            data[name] = dict(plan=plan, fragments=[p + ([span(u, t)] if t else []) for p, u, t in groups])
    else:
        raise SystemExit("只接受一份受控表格结果")
    print("PASS", dict(verify(data)))
    for mutation in ("row", "anchor", "gap", "key", "review"):
        wrong = deepcopy(data)
        first = wrong["matrix"]["fragments"][0]
        if mutation == "row":
            first[-2]["unit"] += 6
        elif mutation == "anchor":
            first.pop(1)
        elif mutation == "gap":
            first[-1]["from"] = 1
        elif mutation == "key":
            wrong["quote"]["plan"]["columns"].pop()
        else:
            wrong["conflict"]["fragments"].append(first)
        try:
            verify(wrong)
        except AssertionError:
            continue
        raise AssertionError("错误表格方案通过校验")


if __name__ == "__main__":
    exercise()
