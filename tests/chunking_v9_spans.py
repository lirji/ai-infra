"""独立按 PDF 物理读序构造标注，单元格内的续写不得吞掉相邻金额。"""
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from chunking_v9 import evaluate

identity = dict(partition="org", generation="spans-v1", docId="offer", version="1",
                revision="r1", profile="5"*64, artifact="fixture")
# 文本流与逻辑列序不同。第一行金额出现在描述第二行之前，共用类别只出现在原文一次。
text = ("Offer\nNo Category Description Price(USD)\n1 Valve Blue 125.00\n"
        "stainless steel\n2 Red 90.00\n")
cells = [
    ("Offer", 1, 3), ("No", 1, 1), ("Category", 1, 2), ("Description", 2, 3),
    ("Price(USD)", 2, 4), ("1", 3, 1), ("Valve", 3, 2), ("Blue", 3, 3),
    ("125.00", 3, 4), ("stainless steel", 3, 3), ("2", 4, 1), ("Red", 4, 3), ("90.00", 4, 4),
]
labels = []
cursor = 0
for word, row, column in cells:
    start = text.index(word, cursor)
    cursor = start + len(word)
    labels.append(dict(unit="0", page=1, table=1, row=row, column=column, text=word,
                       **{"from": start, "to": cursor}))
head = [1, 2, 0, 3, 4]
gold = [[labels[i] for i in head + order] for order in ([5, 6, 7, 9, 8], [10, 6, 11, 12])]

if len(sys.argv) == 2:
    archive = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
elif len(sys.argv) == 1:
    groups = []
    for index, group in enumerate(gold):
        entries = [dict(unit=0, location=dict(page=1, table=1), text=s["text"],
                        row=s["row"], column=s["column"], **{"from": s["from"], "to": s["to"]})
                   for s in group]
        groups.append(dict(id=index, entries=entries))
    archive = dict(identity=dict(partition="org", generation="spans-v1", document="offer", version=1,
                                 revision="r1", profile="5"*64, artifact="fixture"),
                   selection=dict(partial=False, groups=groups))
else:
    raise SystemExit("只接受一份合并表格归档样本")


def score(data):
    return evaluate([dict(status="OK", allowed=[identity], gold=dict(identity, ranges=group),
                          archives=[data]) for group in gold])


assert len(archive["selection"]["groups"]) == 2
assert score(archive)["mrr"] == .75
for change in ("anchor", "price", "tail", "column", "grid", "header", "raw"):
    invalid = deepcopy(archive)
    first, second = [g["entries"] for g in invalid["selection"]["groups"]]
    if change == "anchor":
        second[6]["row"] = 4
    elif change == "price":
        first[-1] = second[-1]
    elif change == "tail":
        first.pop(-2)
    elif change == "column":
        first[-2]["column"] = 4
    elif change == "grid":
        second[-1]["location"]["table"] = 2
    elif change == "header":
        second.insert(4, second[2])
    else:
        start, end = first[7]["from"], first[8]["to"]
        first[7:9] = [dict(first[7], text=text[start:end], to=end)]
    assert score(invalid)["missing"] == 1
print("PASS 双层合并表头、共用类别锚点与 19 个行列范围，7 种错引均未命中")
