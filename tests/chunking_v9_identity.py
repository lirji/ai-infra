"""用独立 Unicode 分类核对知识服务身份字段的首尾与中间位置。"""
from functools import lru_cache
from unicodedata import category

from chunking_v9_physical import exact, load, negative


@lru_cache(maxsize=1)
def expected():
    controls = []
    edges = []
    surrogates = 0
    for code in range(0x10000):
        kind = category(chr(code))
        if kind == "Cs":
            surrogates += 1
        if kind == "Cc":
            controls.append(code)
        if kind in {"Cc", "Zs", "Zl", "Zp"}:
            edges.append(code)
    return dict(left=edges, right=edges.copy(), interior=controls, unpaired=surrogates,
                paired=category(chr(0x20000)) == "Lo", production="HOLD")


def verify(record):
    exact(record, expected())


def main():
    record = load(expected)
    verify(record)
    negative(verify, record, [
        lambda r: r["left"].remove(0xA0), lambda r: r["right"].remove(0x202F),
        lambda r: r["left"].remove(0x2007), lambda r: r["interior"].remove(0),
        lambda r: r["interior"].remove(0x85), lambda r: r["interior"].append(0x20),
        lambda r: r["left"].append(0x5F), lambda r: r.update(paired=False),
        lambda r: r.update(paired=1), lambda r: r.update(unpaired=2047),
        lambda r: r.update(production="GO"), lambda r: r.update(tenant="private"),
    ])
    print("PASS 身份边界 65,536 个码元、扩展汉字及 12 个反例")


if __name__ == "__main__":
    main()
