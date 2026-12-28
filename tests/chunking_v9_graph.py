"""核对受限图谱的来源遍历、桥接撤权与覆盖后的可达性。"""
from chunking_v9_physical import exact, load, negative


def fixture():
    return dict(hops=[1, 2, 3], authorityChecks=3, after=1, version=2, production="HOLD")


def verify(record):
    exact(record, fixture())


def main():
    record = load(fixture)
    verify(record)
    negative(verify, record, [
        lambda r: r.update(hops=[1, 3, 3]), lambda r: r.update(authorityChecks=1),
        lambda r: r.update(after=3), lambda r: r.update(version=1), lambda r: r.update(after=True),
        lambda r: r.update(raw="hidden"), lambda r: r.update(production="GO"),
    ])
    print("PASS 图谱逐跳来源、撤权、换版隔离及 7 个反例")


if __name__ == "__main__":
    main()
