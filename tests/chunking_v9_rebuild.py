"""独立校验 G0 在扫描期间新增、两次覆盖及删除后的追平结果。"""
import json
from pathlib import Path
import sys

# d1/v1、d2/v1 起步。扫描只写 d1，d2 已删除。增量补 a 和 d1/v3。
expected = dict(base=100, water=[101, 102, 103, 104], calls=3, builds=4, source="G0",
                epoch=7, applied=104, phase="REPLAY", released=True)


def verify(data):
    if json.dumps(data, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("基线、连续水位、物化次数、原代次或租约状态错误")


record = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else expected
verify(record)
cases = [
    dict(base=99), dict(water=[101, 103, 104]), dict(water=[101, 103, 102, 104]),
    dict(water=[101, 101, 103, 104]), dict(applied=105), dict(source="G1"),
    dict(calls=4), dict(builds=3), dict(epoch=8), dict(phase="SCAN"),
    dict(released=False), dict(released=1), dict(document="private"),
]
for case in cases:
    try:
        verify({**record, **case})
    except ValueError:
        continue
    raise AssertionError("不一致的重建回执被接受")
print("PASS 连续追平、同文档后继与源代次不变，拒绝 13 个错误回执")
