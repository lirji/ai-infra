"""维护资格不能直接解封读取，操作前后均须处于停读状态。"""
from chunking_v9_physical import exact, load, negative


def fixture():
    return dict(source="G1", target="G0", before="SUSPENDED", after="SUSPENDED", resumed="OPEN",
                epoch=9, sequence=107, fence=1, production="HOLD")


def verify(record):
    exact(record, fixture())


def main():
    record = load(fixture)
    verify(record)
    negative(verify, record, [
        lambda r: r.update(before="OPEN"), lambda r: r.update(after="OPEN"),
        lambda r: r.update(resumed="SUSPENDED"), lambda r: r.update(epoch=8), lambda r: r.update(sequence=106),
        lambda r: r.update(fence=0), lambda r: r.update(fence=True), lambda r: r.update(target="G1"),
        lambda r: r.update(production="GO"), lambda r: r.update(approval="other"),
    ])
    print("PASS 停读追平、切换后保持停读、复验恢复及 10 个反例")


if __name__ == "__main__":
    main()
