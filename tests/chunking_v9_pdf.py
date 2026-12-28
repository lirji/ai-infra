"""按独立物理页标注复验一条跨页描述，禁止把相邻行、同页同词或缺失的键算成命中。"""
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from chunking_v9 import evaluate

expected = dict(partition="org", generation="pdf-v1", docId="quote", version="1",
                revision="revision", profile="3" * 64, artifact="fixture")
labels = []
for page, text, positions in (
        (1, "No SKU Description 16 AA plain 17 AB part[more] ", (0, 1, 2, 6, 7, 8)),
        (2, "No SKU Description 17 AB [continued]end 18 AC plain ", (0, 1, 2, 3, 4, 5))):
    offset = 0
    for index, value in enumerate(text.split()):
        end = offset + len(value)
        if index in positions:
            labels.append(dict(unit=str(page-1), page=page, text=value, **{"from": offset, "to": end}))
        offset = end + 1

if len(sys.argv) == 2:
    archive = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
elif len(sys.argv) == 1:
    entries = [dict(unit=int(s["unit"]), location=dict(page=s["page"]), text=s["text"],
                    **{"from": s["from"], "to": s["to"]}) for s in labels]
    archive = dict(identity=dict(partition="org", generation="pdf-v1", document="quote", version=1,
                                 revision="revision", profile="3" * 64, artifact="fixture"),
                   selection=dict(partial=False, groups=[dict(id=1, entries=entries)]))
else:
    raise SystemExit("只接受一份跨页归档样本")

case = dict(status="OK", allowed=[expected], gold=dict(expected, ranges=labels), archives=[archive])
assert len(archive["selection"]["groups"]) == 1
assert evaluate([case])["recall3"] == 1
for change in ("page", "key", "offset", "order", "neighbor", "marker"):
    invalid = deepcopy(case)
    entries = invalid["archives"][0]["selection"]["groups"][0]["entries"]
    if change == "page":
        entries[-1]["location"]["page"] = 1
    elif change == "key":
        entries.pop(-2)
    elif change == "offset":
        entries[4]["from"] += 1
        entries[4]["to"] += 1
    elif change == "order":
        entries.reverse()
    elif change == "neighbor":
        entries[3]["text"] = "16"
    else:
        entries.pop()
    assert evaluate([invalid])["missing"] == 1
print("PASS 跨页描述、双侧行键和 12 个物理范围，6 种错误均未命中")
