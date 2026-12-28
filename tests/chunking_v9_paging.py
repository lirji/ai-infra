"""按独立的标识序列和页预算推导跨窗口扫描次数。"""
from chunking_v9_physical import exact, load, negative


def fixture():
    expected = [f"item-{n}" for n in range(100000, 108323)]
    limit, capacity = 29, 8192
    windows = [expected[n:n + capacity] for n in range(0, len(expected), capacity)]
    pages = sum((len(window) + limit - 1) // limit for window in windows)
    return dict(items=len(expected), scans=len(windows), pages=pages, pageLimit=limit,
                window=capacity, last=expected[-1], production="HOLD")


def verify(record):
    exact(record, fixture())


def main():
    record = load(fixture)
    verify(record)
    negative(verify, record, [
        lambda r: r.update(items=8192), lambda r: r.update(items=16646),
        lambda r: r.update(scans=1), lambda r: r.update(scans=r["pages"]),
        lambda r: r.update(pages=r["pages"] - 1), lambda r: r.update(pageLimit=64),
        lambda r: r.update(last="item-108321"), lambda r: r.update(window=8323),
        lambda r: r.update(production="GO"), lambda r: r.update(cursor="hidden"),
    ])
    print("PASS 有界分页、跨窗口尾页、扫描次数及 10 个反例")


if __name__ == "__main__":
    main()
