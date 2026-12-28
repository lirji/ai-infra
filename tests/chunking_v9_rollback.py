"""独立核对隔离往返剧本，防止回切时复活已删除内容或丢失最新覆盖。"""
import json
from pathlib import Path
import sys


def verify(data):
    expected = {"epochs": [7, 8, 9], "water": [103, 105, 106, 107],
                "visible": {"d1": 3}, "target": "G0", "sequence": 107}
    if json.dumps(data, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("回切纪元、检查点、可见版本或最终路由不符")


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("回执字段重复")
    return result


def main():
    if len(sys.argv) > 2:
        raise SystemExit("只接受单份隔离回执")
    if len(sys.argv) == 2:
        raw = Path(sys.argv[1]).read_bytes()
        if len(raw) > 4096:
            raise ValueError("回执超出范围")
        record = json.loads(raw, object_pairs_hook=unique)
    else:
        record = dict(epochs=[7, 8, 9], water=[103, 105, 106, 107],
                      visible={"d1": 3}, target="G0", sequence=107)
    verify(record)
    cases = [dict(epochs=[7, 8, 7]), dict(epochs=[7, 9]), dict(target="G1"),
             dict(sequence=106), dict(sequence=107.0), dict(water=[103, 106, 107]),
             dict(water=[103, 105, 107, 106]), dict(visible={}), dict(visible={"d1": 2}),
             dict(private_text="hidden")]
    for deleted in ("d2", "d3", "d4"):
        cases.append(dict(visible={"d1": 3, deleted: 1}))
    for change in cases:
        try:
            verify({**record, **change})
        except ValueError:
            continue
        raise AssertionError("错误回执应被拒绝")
    try:
        json.loads('{"target":"G1","target":"G0"}', object_pairs_hook=unique)
    except ValueError:
        print("PASS 回切纪元、水位、墓碑与最新版本，拒绝 14 个错误回执")
        return
    raise AssertionError("重复字段应被拒绝")


if __name__ == "__main__":
    main()
