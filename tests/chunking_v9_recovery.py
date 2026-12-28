"""核对恢复时的外部上限、原目录隔离、重复恢复拒绝以及单次观测时长。"""
from chunking_v9_physical import exact, load, negative


def fixture():
    return dict(stale=106, sequence=107, maxEpoch=12, epoch=13, maxFence=6, fence=7, sourceBlocked=True,
                duplicateBlocked=True, elapsedMillis=1000, production="HOLD")


def verify(record):
    if type(record) is not dict or type(record.get("elapsedMillis")) is not int or record["elapsedMillis"] <= 0:
        raise ValueError("缺少隔离恢复耗时")
    expected = fixture()
    expected["elapsedMillis"] = record["elapsedMillis"]
    exact(record, expected)
    if (record["epoch"] <= record["maxEpoch"] or record["fence"] <= record["maxFence"]
            or record["sequence"] <= record["stale"]):
        raise ValueError("未隔离旧备份或旧凭据")


def main():
    record = load(fixture)
    verify(record)
    negative(verify, record, [
        lambda r: r.update(stale=107), lambda r: r.update(sequence=106),
        lambda r: r.update(fence=6), lambda r: r.update(epoch=12),
        lambda r: r.update(elapsedMillis=0), lambda r: r.update(elapsedMillis=True),
        lambda r: r.update(sourceBlocked=False), lambda r: r.update(duplicateBlocked=False),
        lambda r: r.update(production="GO"), lambda r: r.update(secret="hidden"),
    ])
    print("PASS 旧备份隔离、提升栅栏、单副本恢复及 10 个反例")


if __name__ == "__main__":
    main()
