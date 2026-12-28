"""目录核销须晚于数据库封锁，断线时仍保留待处理计数。"""
from chunking_v9_physical import exact, load, negative


def fixture():
    return dict(before=1, closed=True, pendingAtCrash=1, pendingAfterRetry=0,
                unmatched=0, writers=0, jobs=0, gate="DRAINING", production="HOLD")


def verify(record):
    exact(record, fixture())


def main():
    record = load(fixture)
    verify(record)
    negative(verify, record, [
        lambda r: r.update(before=0), lambda r: r.update(closed=False), lambda r: r.update(closed=1),
        lambda r: r.update(pendingAtCrash=0), lambda r: r.update(pendingAfterRetry=-1),
        lambda r: r.update(unmatched=1), lambda r: r.update(writers=1), lambda r: r.update(jobs=1),
        lambda r: r.update(gate="OPEN"), lambda r: r.update(production="GO"),
        lambda r: r.pop("pendingAtCrash"), lambda r: r.update(request="other"),
    ])
    print("PASS SQL 核销、保留计数、目录幂等恢复及 12 个反例")


if __name__ == "__main__":
    main()
