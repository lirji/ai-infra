"""以迁移手册的业务序列独立推演读视图，拒绝只改指针、错版本和墓碑复活。"""
from copy import deepcopy
from pathlib import Path
import json
import sys


def expected():
    state = {"d1": (1, "r1"), "d2": (3, "r2")}
    changes = [
        ("d1", 2, "r3", False), ("d2", 3, "r2", True), ("d3", 1, "r4", False),
        ("d1", 3, "r5", False), ("d3", 1, "r4", True), ("d4", 1, "r6", False),
        ("d4", 1, "r6", True),
    ]
    events, views = [], []

    def capture(epoch):
        generation = "G1" if epoch == 8 else "G0"
        views.append(dict(tenant="A", generation=generation, epoch=epoch, sequence=100 + len(events),
                          visible={k: f"{v}/{generation}{r}" for k, (v, r) in state.items()}))

    capture(7)
    for seq, (doc, version, revision, deleted) in enumerate(changes, 101):
        events.append(dict(id=doc, version=version, revision=revision, sequence=seq, deleted=deleted))
        if deleted:
            assert state.pop(doc) == (version, revision)
        else:
            state[doc] = (version, revision)
        if seq == 103:
            capture(7)
            capture(8)
        elif seq in (106, 107):
            capture(8)
    capture(9)
    return dict(events=events, views=views)


def verify(record):
    if json.dumps(record, sort_keys=True) != json.dumps(expected(), sort_keys=True):
        raise ValueError("跨代读视图或增量不符合手册")


record = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else expected()
verify(record)
mutations = [
    lambda d: d["events"].pop(2),
    lambda d: d["events"].reverse(),
    lambda d: d["events"][1].update(deleted=False),
    lambda d: d["views"][2].update(tenant="B"),
    lambda d: d["views"][-1].update(epoch=7),
    lambda d: d["views"][-1]["visible"].update(d1="2/G0r3"),
    lambda d: d["views"][-1]["visible"].update(d4="1/G0r6"),
    lambda d: d["views"][2]["visible"].update(d3="1/G0r4"),
]
for mutate in mutations:
    wrong = deepcopy(record)
    mutate(wrong)
    try:
        verify(wrong)
    except ValueError:
        continue
    raise AssertionError("错误读视图被接受")
print("PASS 往返 6 个视图、7 条增量和 8 种异常")
