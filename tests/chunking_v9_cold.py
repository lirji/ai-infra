"""按独立事件序列核对第二次恢复的 SQL、权限、原文和引用，禁止复用已发出的纪元。"""
from chunking_v9_physical import exact, load, negative, timeline
from chunking_v9_recovery import fixture as previous


def fixture():
    return dict(sequence=107, epoch=14, fence=8, tasks=8, deleted=3, verified=1, liveVersion=3, oldSequence=106,
                blocked=["missing-original", "old-permissions", "missing-evidence", "old-directory", "new-grant"],
                production="HOLD")


def verify(receipt):
    exact(receipt, fixture())
    events, live, tombstones, writes = timeline()
    prior = previous()
    if (receipt["oldSequence"] != prior["stale"] or receipt["sequence"] != prior["sequence"]
            or receipt["epoch"] <= prior["epoch"] or receipt["fence"] <= prior["fence"]
            or receipt["tasks"] != writes or receipt["deleted"] != len(tombstones)
            or receipt["verified"] != len(live) or live != {"d1": receipt["liveVersion"]}
            or events[-1]["sequence"] != receipt["sequence"]):
        raise ValueError("冷恢复回执与原始事件或前次恢复栅栏不一致")


def main():
    record = load(fixture)
    verify(record)
    failures = [
        lambda r: r.update(epoch=13), lambda r: r.update(fence=7), lambda r: r.update(sequence=106),
        lambda r: r.update(oldSequence=107), lambda r: r.update(tasks=7), lambda r: r.update(deleted=2),
        lambda r: r.update(verified=True), lambda r: r.update(liveVersion=2), lambda r: r.update(production="GO"),
        lambda r: r.update(grants=[]), lambda r: r["blocked"].append("old-directory"),
    ]
    failures.extend(lambda r, i=i: r["blocked"].pop(i) for i in range(5))
    negative(verify, record, failures)
    print(f"PASS 新业务副本、历史授权拒绝、第三人变更及 {len(failures)} 个反例")


if __name__ == "__main__":
    main()
