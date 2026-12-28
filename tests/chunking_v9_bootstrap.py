"""独立核对隔离接管的预览、登记回执及脱敏边界。"""
from copy import deepcopy
import json
from pathlib import Path
import re
import sys


def verify(records):
    if type(records) is not list or len(records) != 2:
        raise ValueError("缺少成对回执")
    for item, state in zip(records, ("PREVIEW", "STAGED")):
        if type(item) is not dict or set(item) != {
                "state", "digest", "profile", "manifest", "live", "tombstones"}:
            raise ValueError("字段超出汇总范围")
        if item["state"] != state or any(type(item[k]) is not int or item[k] != count
                                         for k, count in (("live", 1), ("tombstones", 0))):
            raise ValueError("隔离业务清单不符")
        for key in ("digest", "profile", "manifest"):
            if (type(item[key]) is not str or not re.fullmatch("[0-9a-f]{64}", item[key])
                    or item[key] != records[0][key]):
                raise ValueError("摘要缺失或发生漂移")


preview = dict(state="PREVIEW", digest="1"*64, profile="2"*64, manifest="3"*64, live=1, tombstones=0)
records = (json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1
           else [preview, dict(preview, state="STAGED")])
verify(records)
for change in (
        lambda r: r.pop(), lambda r: r.reverse(), lambda r: r[0].update(job="unexpected"),
        lambda r: r[1].update(state="OPEN"), lambda r: r[0].update(live=True),
        lambda r: r[1].update(tombstones=1), lambda r: r[0].update(profile=None),
        lambda r: r[1].update(manifest=""), lambda r: r[1].update(digest="0"*64 if r[0]["digest"] != "0"*64 else "1"*64)):
    bad = deepcopy(records)
    change(bad)
    try:
        verify(bad)
    except ValueError:
        continue
    raise AssertionError("错误的候选回执被接受")
print("PASS G0 预览与登记一致、汇总脱敏及 9 个反例")
