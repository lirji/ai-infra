"""用相邻规则和例外核对 Java 逐句协议，拒绝真实回执和非公开字段。"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys


def digest(fields):
    result = hashlib.sha256()
    for field in fields:
        if field is None:
            result.update(b"\xff"*4)
        else:
            data = str(field).encode("utf-8")
            result.update(len(data).to_bytes(4, "big"))
            result.update(data)
    return result.hexdigest()


def original():
    entries = []
    fields = ["sentence-group/1", "g1", "policy", 1]
    for start, end, text in [(0, 6, "七天内可退。"), (6, 12, "定制品除外。")]:
        location = {"unit": 0, "from": start, "to": end, "page": None, "paragraph": None,
                    "sheet": None, "table": None, "row": None, "column": None, "lineStart": 1, "lineEnd": 1}
        entries.append({"text": text, "range": location})
        fields.extend([text, *location.values()])
    group = dict(id="g1", document="policy", version=1, entries=entries)
    return dict(evidence=dict(receipt="0"*64, groups=[group], partial=False),
                proof=dict(receipt="0"*64, groups={"g1": digest(fields)}))


expected = original()
assert expected["proof"]["groups"]["g1"] == "44877148812c23fa9adb29d152166d9f9edb9edbb2a83500d2b27f3df052d0b9"
sample = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else original()


def verify(value):
    # 不能因 Python 的 False == 0 或 1.0 == 1 放过协议类型漂移。
    return json.dumps(value, sort_keys=True) == json.dumps(expected, sort_keys=True)


assert verify(sample)
for mutation in ("omit", "swap", "other", "offset", "digest", "receipt", "leak", "type"):
    bad = deepcopy(sample)
    group = bad["evidence"]["groups"][0]
    entries = group["entries"]
    if mutation == "omit":
        entries.pop()
    elif mutation == "swap":
        entries.reverse()
    elif mutation == "other":
        group["document"] = "another"
    elif mutation == "offset":
        entries[-1]["range"]["from"] -= 1
    elif mutation == "digest":
        bad["proof"]["groups"]["g1"] = "f"*64
    elif mutation == "receipt":
        bad["evidence"]["receipt"] = "1"*64
    elif mutation == "leak":
        group["objectKey"] = "internal"
    else:
        group["version"] = True
    assert not verify(bad), mutation
print("PASS 主规则和例外的逐句协议及范围摘要，8 种错误均被拒绝")
