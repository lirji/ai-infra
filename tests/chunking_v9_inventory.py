"""独立检查隔离演练中单文档盘点报告。固定业务期望，拒绝缺失、额外和类型混淆字段。"""
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

expected = {
    "status": {"generation": "G1", "epoch": 1, "sequence": 1, "readFence": 0,
               "profile": "1" * 64, "gate": "OPEN", "pending": 0},
    "live": 1, "tombstones": 0, "tasks": 1, "unsettled": 0, "inconsistent": 0,
    "verifiedSources": 1, "brokenSources": 0, "unmatchedReservations": 0,
    "manifest": "2" * 64, "empty": False,
}


def verify(report):
    sample = deepcopy(report)
    for container, field, value in [(sample, "manifest", expected["manifest"]),
                                    (sample["status"], "profile", expected["status"]["profile"])]:
        if not re.fullmatch("[0-9a-f]{64}", container[field]):
            raise ValueError("摘要格式错误")
        container[field] = value
    if json.dumps(sample, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("首代发布后的盘点与独立业务预期不一致")


record = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else expected
verify(record)
changes = [
    lambda d: d.update(unmatchedReservations=1), lambda d: d.update(verifiedSources=0),
    lambda d: d.update(tombstones=1), lambda d: d.update(brokenSources=1),
    lambda d: d.update(empty=True), lambda d: d.update(tasks=True),
    lambda d: d.update(objectKey="unexpected"), lambda d: d.update(manifest="invalid"),
    lambda d: d["status"].update(pending=1), lambda d: d["status"].update(generation="G2"),
    lambda d: d["status"].update(readFence=1), lambda d: d["status"].update(gate="SUSPENDED"),
]
for change in changes:
    changed = deepcopy(record)
    change(changed)
    try:
        verify(changed)
    except ValueError:
        continue
    raise AssertionError("错误清单被接受")
print("PASS 首代原件、任务、墓碑及保留汇总和 12 个反例")
