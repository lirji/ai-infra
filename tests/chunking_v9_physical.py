"""按真实导出的连续事件重新构造业务可见集，独立验证回切前后的水位与覆盖。"""
from copy import deepcopy
import json
from pathlib import Path
import sys


def unique(items):
    obj = dict(items)
    if len(items) != len(obj):
        raise ValueError("重复的回执字段")
    return obj


def load(fixture):
    if len(sys.argv) == 1:
        return fixture()
    if len(sys.argv) != 2:
        raise SystemExit("只接受一份隔离演练回执")
    path = Path(sys.argv[1])
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 16384:
        raise ValueError("演练回执太大或不可用")
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def exact(a, b):
    if json.dumps(a, sort_keys=True, allow_nan=False) != json.dumps(b, sort_keys=True, allow_nan=False):
        raise ValueError("演练结果与独立预期不一致")


def negative(verify, data, mutations):
    for mutate in mutations:
        case = deepcopy(data)
        mutate(case)
        try:
            verify(case)
        except ValueError:
            continue
        raise AssertionError("错误演练回执应被拒绝")


# 手册第 5 节在 100 之前预置两份文档。- 代表删除当前版，不推进业务版本。
STEPS = ["d1", "d2", "d2", "d2", "d1", "-d2", "d3", "d1", "-d3", "d4", "-d4"]
CHECKS = {100: {"d1": 1, "d2": 3}, 103: {"d1": 2, "d3": 1}, 105: {"d1": 3},
          106: {"d1": 3, "d4": 1}, 107: {"d1": 3}}


def timeline():
    visible, deleted, writes = {}, set(), 0
    rows = []
    for sequence, action in enumerate(STEPS, 97):
        doc = action.lstrip("-")
        deleting = action.startswith("-")
        if deleting:
            version = visible.pop(doc)
            deleted.add(doc)
        else:
            if doc in deleted:
                raise ValueError("墓碑复活")
            writes += 1
            version = visible[doc] = visible.get(doc, 0) + 1
        if sequence in CHECKS:
            exact(visible, CHECKS[sequence])
        rows.append(dict(id=doc, sequence=sequence, version=version, deleted=deleting))
    return rows, visible, deleted, writes


def fixture():
    rows, live, deleted, writes = timeline()
    return dict(applied=list(CHECKS)[1:], epoch=9, sequence=rows[-1]["sequence"], target="G0",
                live=len(live), deleted=len(deleted), tasks=writes, version=live["d1"],
                production="HOLD", events=rows)


def verify(record):
    exact(record, fixture())
    visible, tombstones = {}, set()
    for row in record["events"]:
        doc, version = row["id"], row["version"]
        if row["deleted"]:
            exact(visible.pop(doc), version)
            tombstones.add(doc)
        else:
            if doc in tombstones:
                raise ValueError("已删除内容被错误恢复")
            exact(visible.get(doc, 0) + 1, version)
            visible[doc] = version
        if row["sequence"] in CHECKS:
            exact(visible, CHECKS[row["sequence"]])
    exact(visible, {"d1": record["version"]})
    exact(len(tombstones), record["deleted"])


def main():
    record = load(fixture)
    verify(record)
    negative(verify, record, [
        lambda r: r.update(epoch=8), lambda r: r.update(production="GO"), lambda r: r.update(sequence=106),
        lambda r: r.update(target="G1"), lambda r: r.update(version=2), lambda r: r.update(live=True),
        lambda r: r.update(deleted=2), lambda r: r.update(tasks=9), lambda r: r.update(private_text="x"),
        lambda r: r["events"].pop(), lambda r: r["events"].reverse(), lambda r: r["applied"].pop(1),
        lambda r: r["events"][5].update(deleted=False), lambda r: r["events"][1].update(version=1.0),
        lambda r: r["events"][7].update(id="other"), lambda r: r["events"][10].update(sequence=106),
    ])
    print("PASS 真实组件往返的 11 条增量、5 个检查点、3 份墓碑及 16 个反例")


if __name__ == "__main__":
    main()
