"""仅接受专用三代演练的精确回收和保护集合。"""
from chunking_v9_physical import exact, load, negative


def fixture():
    return dict(retired="G0", active="G2", production="HOLD",
                removed=dict(VECTOR=1, KEYWORD=1, EVIDENCE=3), lost=3, calls=5,
                preserved=["G1", "G2", "neighbor", "source"])


def verify(record):
    exact(record, fixture())
    if sum(record["removed"].values()) != record["calls"]:
        raise ValueError("删除重复或遗漏")


def main():
    record = load(fixture)
    verify(record)
    negative(verify, record, [
        lambda r: r.update(calls=6), lambda r: r.update(calls=4), lambda r: r.update(lost=2),
        lambda r: r["removed"].update(EVIDENCE=0), lambda r: r["removed"].update(KEYWORD=True),
        lambda r: r["removed"].update(SOURCE=1), lambda r: r.update(retired="G1"),
        lambda r: r.update(active="G0"), lambda r: r.update(path="other"), lambda r: r.update(production="GO"),
        *(lambda r, index=i: r["preserved"].pop(index) for i in range(4)),
    ])
    print("PASS 三类存储、精确删除、回执丢失重试、四类保护对象及 14 个反例")


if __name__ == "__main__":
    main()
