"""独立核对无重印表头的报价。首页给出列名和单位，末页给出表号、行号、描述与金额。"""
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from chunking_v9 import evaluate

expected = dict(partition="org", generation="grid-v1", docId="series", version="1",
                revision="r1", profile="4"*64, artifact="fixture")
labels = []
for page, text, fields in (
        (1, "Table 7\nNo Description Price(USD)\n", ("No", "Description", "Price(USD)")),
        (3, "Table 7 (continued)\n5 steel valve 500\n", ("Table 7 (continued)", "5", "steel valve", "500"))):
    cursor = 0
    for value in fields:
        start = text.index(value, cursor)
        cursor = start + len(value)
        # 第三页只有一行表体，续表说明位于网格外，不伪造其行列。
        column = fields.index(value) + (1 if page == 1 else 0)
        cell = dict(table=1, row=1, column=column) if column else {}
        labels.append(dict(unit=str(page-1), page=page, text=value, **cell, **{"from": start, "to": cursor}))

if len(sys.argv) == 2:
    archive = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
elif len(sys.argv) == 1:
    entries = [dict(unit=int(s["unit"]), location=dict(page=s["page"], table=s.get("table")),
                    row=s.get("row"), column=s.get("column"), text=s["text"],
                    **{"from": s["from"], "to": s["to"]}) for s in labels]
    archive = dict(identity=dict(partition="org", generation="grid-v1", document="series", version=1,
                                 revision="r1", profile="4"*64, artifact="fixture"),
                   selection=dict(partial=False, groups=[dict(id=0, entries=entries)]))
else:
    raise SystemExit("只接受一份续表归档样本")

case = dict(status="OK", allowed=[expected], gold=dict(expected, ranges=labels), archives=[archive])
assert len(archive["selection"]["groups"]) == 1
assert evaluate([case])["recall3"] == 1
for change in ("page", "unit", "table", "word", "row", "price", "offset"):
    invalid = deepcopy(case)
    entries = invalid["archives"][0]["selection"]["groups"][0]["entries"]
    if change == "page":
        entries[0]["location"]["page"] = 3
    elif change == "unit":
        entries[2]["text"] = "Price(EUR)"
    elif change == "table":
        entries[3]["text"] = "Table 8 (continued)"
    elif change == "word":
        entries[5]["text"] = "steel"
        entries[5]["to"] = entries[5]["from"] + 5
    elif change == "row":
        entries[4]["text"] = "4"
    elif change == "price":
        entries[6]["text"] = "400"
    else:
        entries[1]["from"] += 1
        entries[1]["to"] += 1
    assert evaluate([invalid])["missing"] == 1
print("PASS 首页表头和第三页报价共 7 个物理范围，7 种错引均未命中")
