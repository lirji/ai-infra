"""独立重建 CSV 原件、模板摘要和代次规格，验证审批与任务绑定。"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys


def digest(*parts):
    result = hashlib.sha256()
    for part in parts:
        data = part.encode("utf-8")
        result.update(len(data).to_bytes(4, "big"))
        result.update(data)
    return result.hexdigest()


def policy(revision):
    return digest("table-policy/4", "A", "orders", "0", "", "1", "orders", str(revision),
                  "false", "2", digest("ID"), digest("Price"), "1", "1:LITERAL", "pdf-series/1")


def original():
    content = b"ID,Price\n001,17\n002,19\n"
    checksum = hashlib.sha256(content).hexdigest()
    ref = dict(bucket="memory", objectKey=f"A/doc/v1/sha256-{checksum}/source",
               contentHash="sha256:" + checksum, contentType="text/csv", size=len(content))
    return digest("doc", "1", "u", "id", "test.csv", json.dumps(ref, separators=(",", ":")))


def profile(spec):
    space = spec["space"]
    model = digest("embedding/1", space["provider"], space["modelDigest"], space["tokenizerDigest"],
                   space["preprocessingDigest"], space["queryInstruction"], space["documentInstruction"],
                   str(space["dimension"]), str(space["normalized"]).lower(), space["distance"])
    fields = [item for pair in sorted(spec["splitting"].items()) for item in pair]
    return digest("knowledge-structured-v9", spec["parserDigest"], spec["rulesDigest"],
                  spec["sinksDigest"], model, *fields)


fixture = Path(__file__).with_name("chunking_v9_template_fixture.json")
baseline = json.loads(fixture.read_text())
sample = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else deepcopy(baseline)


def verify(data):
    record = deepcopy(data)
    history = record["history"]
    submitted = history["submission"].pop("submittedAt")
    reviewed = history["review"].pop("decidedAt")
    assert 0 < submitted <= reviewed
    assert history["review"]["decision"] == "APPROVE" and history["revocation"] is None
    assert history["review"]["reviewer"] != history["submission"]["author"]
    assert history["submission"]["digest"] == history["review"]["digest"] == policy(1)
    assert data["next"] == policy(3) != policy(1)
    assert data["spec"]["splitting"]["table.templates"] == policy(1)
    assert data["pin"] == dict(partition="A", job="job", input=original(), source="orders",
                               revision=1, digest=policy(1), generation="G1", epoch=1,
                               readFence=0, profile=profile(data["spec"]))
    assert data["key"] == dict(mode="DECLARED", columns=[0], reason="OK")
    # 固定完整业务定义和配置，拒绝内容与摘要一起被换掉。
    assert record == baseline


baseline["history"]["submission"].pop("submittedAt")
baseline["history"]["review"].pop("decidedAt")
verify(sample)
mutations = [
    ("pin.partition", "B"), ("pin.epoch", 2), ("pin.input", "0"*64), ("pin.readFence", 1),
    ("pin.digest", policy(3)), ("pin.revision", 3), ("history.review.reviewer", "writer"),
    ("history.review.decision", "REJECT"), ("history.revocation", {"actor": "reviewer"}),
    ("spec.splitting.maxSize", "121"), ("key.columns", [1]), ("history.submission.definition.sheets", []),
]
for path, value in mutations:
    invalid = deepcopy(sample)
    target = invalid
    *parents, key = path.split(".")
    for name in parents:
        target = target[name]
    target[key] = value
    try:
        verify(invalid)
    except AssertionError:
        continue
    raise AssertionError(path)
print("PASS 原件、审批、模板和代次独立核对，12 种错误绑定均被拒绝")
