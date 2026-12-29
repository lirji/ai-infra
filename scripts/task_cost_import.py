"""按外部固定的清单接收已确认账单。每个授权项目独立保管快照目录。"""

import argparse
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from task_cost import reconcile
from v9_evaluation import MAX_BYTES, canonical, digest, fields, integer, token
from v9_readiness import digest as raw_digest
from v9_readiness import parse, read, require


def batches(root, m):
    """上游独立固定每个来源的末页和总量，逐页复核原始字节及序号链。"""
    fields(
        m,
        "schema project tenant app source previous exports start end cutoff mappingRevision policyRevision",
    )
    fields(m["exports"], "orders gateway settlement")
    rows = {k: [] for k in ("TASKS", "LINKS", "OUTCOMES", "USAGE")}
    total_bytes = 0
    token(m["mappingRevision"])
    columns = {
        "TASKS": "tenant app task project created",
        "OUTCOMES": "tenant app task source id version status at evidence",
        "LINKS": "tenant app task request attempt",
        "USAGE": "id project at basis nanoUsd evidence",
    }
    token(m["policyRevision"])
    for role, kinds in (
        ("orders", {"TASKS", "OUTCOMES"}),
        ("gateway", {"LINKS"}),
        ("settlement", {"USAGE"}),
    ):
        ref = m["exports"][role]
        fields(ref, "source pages sha256 through count")
        source = token(ref["source"])
        if role == "orders":
            require(source == m["source"])
        folder = root / role
        require(folder.is_dir() and not folder.is_symlink())
        previous = None
        through = count = 0
        ids = set()
        for seq in range(1, integer(ref["pages"], 1, 1000) + 1):
            page = folder / str(seq)
            require(page.is_dir() and not page.is_symlink())
            raw = read(page / "manifest.json", 65536)
            header = parse(raw)
            fields(
                header,
                "schema source scope sequence batchId previousDigest fromExclusive throughInclusive exportedAt start end cutoff mappingRevision policyRevision basis currency files evidenceRef",
            )
            require(header["schema"] == "task-import/1" and source == header["source"])
            require(
                header["scope"]
                == {
                    "tenant": m["tenant"],
                    "app": m["app"],
                    "project": m["project"],
                    "role": role,
                }
            )
            integer(header["scope"]["project"], 1)
            require(
                integer(header["sequence"]) == seq
                and header["previousDigest"] == previous
            )
            require(integer(header["fromExclusive"]) == through)
            require(integer(header["exportedAt"]) >= integer(m["cutoff"]))
            for k in ("start", "end", "cutoff", "mappingRevision", "policyRevision"):
                require(type(header[k]) is type(m[k]) and header[k] == m[k])
            require(header["basis"] == "confirmed" and header["currency"] == "USD")
            token(header["evidenceRef"])
            require(token(header["batchId"]) not in ids)
            ids.add(header["batchId"])
            previous = raw_digest(raw)
            size = len(raw)
            seen = set()
            n = 0
            for item in header["files"]:
                fields(item, "kind rows sha256")
                kind = item["kind"]
                require(kind in kinds and kind not in seen)
                seen.add(kind)
                buf = read(page / (kind + ".jsonl"), 8 * 1024 * 1024 - size)
                size += len(buf)
                total_bytes += len(buf)
                require(total_bytes <= MAX_BYTES)
                require(raw_digest(buf) == item["sha256"])
                n += integer(item["rows"], 0, 500)
                require(n <= 500 and len(rows[kind]) + item["rows"] <= 500)
                require(buf.count(b"\n") <= 500)
                lines = buf.splitlines()
                require(len(lines) == item["rows"])
                for line in lines:
                    record = parse(line)
                    fields(record, columns[kind])
                    if "evidence" in record:
                        token(record["evidence"])
                    rows[kind].append(record)
            require(seen == kinds)
            end = integer(header["throughInclusive"])
            require(end > through if n else end == through)
            through = end
            count += n
        require(
            previous == ref["sha256"]
            and count == integer(ref["count"])
            and through == integer(ref["through"])
        )
    return {
        "window": {
            "schema": "task-outcome/1",
            "source": m["source"],
            "basis": "confirmed",
            "start": m["start"],
            "end": m["end"],
            "cutoff": m["cutoff"],
            "tasks": rows["TASKS"],
            "links": rows["LINKS"],
        },
        "outcomes": rows["OUTCOMES"],
        "usage": rows["USAGE"],
    }


def versioned(manifest, data):
    """版本绑定原始来源与审批口径，避免等额更正吞掉复核记录。"""
    report = reconcile(**data)
    report["version"] = digest(
        [
            report["version"],
            manifest["exports"],
            manifest["mappingRevision"],
            manifest["policyRevision"],
        ]
    )
    return report


def ingest(source, pin, root, project):
    """文件名固定，核对水位和归属后原子追加。旧版本保留原始脱敏输入。"""
    raw = read(source)
    require(raw_digest(raw) == pin)
    m = parse(raw)
    require(integer(m["project"], 1) == project)
    require(m["schema"] == "task-sources/1")
    data = batches(source.parent, m)
    w = data["window"]
    for t in w["tasks"]:
        require(
            t["project"] == project
            and t["tenant"] == token(m["tenant"])
            and t["app"] == token(m["app"])
        )
    report = versioned(m, data)
    key = digest([project, m["tenant"], m["app"], m["source"], w["start"], w["end"]])
    directory = root / key
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not directory.is_symlink() and directory.stat().st_mode & 0o077 == 0)
    # 不覆盖已发布文件。并发追加只允许相同输入复用同一序号。
    seq = 1
    previous = None
    while (directory / f"{seq}.json").exists():
        old = parse(read(directory / f"{seq}.json", 4 * MAX_BYTES))
        require(
            old["manifest"]["previous"] == previous
            and old["report"] == versioned(old["manifest"], old["data"])
        )
        previous = old["report"]["version"]
        if previous == report["version"]:
            return old["report"]
        require(old["report"]["cutoff"] <= w["cutoff"])
        seq += 1
    require(m["previous"] == previous)
    target = directory / f"{seq}.json"
    with NamedTemporaryFile(dir=directory) as f:
        f.write(canonical({"manifest": m, "data": data, "report": report}).encode())
        f.flush()
        os.fsync(f.fileno())
        try:
            os.link(f.name, target)
        except FileExistsError:
            require(read(target, 4 * MAX_BYTES) == read(Path(f.name), 4 * MAX_BYTES))
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("archive", type=Path)
    p.add_argument("--pin", required=True)
    p.add_argument("--project", required=True, type=int)
    args = p.parse_args()
    try:
        report = ingest(args.manifest, args.pin, args.archive, args.project)
        print(canonical(report))
        raise SystemExit(int(report["decision"] == "HOLD"))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        ArithmeticError,
        RecursionError,
        AttributeError,
    ):
        print('{"decision":"HOLD","error":"INVALID_COST_EXPORT"}')
        raise SystemExit(2)
