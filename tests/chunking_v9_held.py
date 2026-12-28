"""恢复读取不能自动消费暂停任务的写资格。"""
from chunking_v9_physical import exact, load, negative


def fixture():
    return dict(held=2, before="SUSPENDED", after="OPEN", generation="G0", epoch=7, sequence=0,
                fence=1, manualRetry="PROCESSING", pending=2, production="HOLD")


def verify(record):
    exact(record, fixture())


def main():
    record = load(fixture)
    verify(record)
    negative(verify, record, [
        lambda r: r.update(held=1), lambda r: r.update(before="OPEN"), lambda r: r.update(after="SUSPENDED"),
        lambda r: r.update(epoch=8), lambda r: r.update(sequence=1), lambda r: r.update(generation="G1"),
        lambda r: r.update(fence=0), lambda r: r.update(manualRetry="READY"), lambda r: r.update(pending=0),
        lambda r: r.update(production="GO"), lambda r: r.update(tenant="internal"),
    ])
    print("PASS 停读队列隔离、显式重试、保留写预留及 11 个反例")


if __name__ == "__main__":
    main()
