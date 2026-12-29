"""只读复核隔离演练、制品和独立验收登记，不具备发布权限。"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from datetime import timezone, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 固定最低集合。被检查的候选报告不能自行删去不利环境或用替身顶替。
REQUIRED = {
    "R0": ("ISOLATED",),
    "R1": ("ISOLATED", "ORGANIZATION"),
    "R2": ("ISOLATED", "ORGANIZATION"),
    "R3": ("ISOLATED", "ORGANIZATION", "TARGET"),
    "R4": ("TARGET",),
    "R5": ("ISOLATED", "OFFSITE"),
    "R6": ("ENTERPRISE",),
    "R7": ("TARGET",),
}
ROLES = {"business", "permissions", "operations"}
HEX = re.compile(r"[a-f0-9]{64}")
ID = re.compile(r"[A-Za-z0-9_-]{1,96}")


def require(ok):
    if not ok:
        raise ValueError("invalid evidence")


def unique(items):
    obj = dict(items)
    require(len(obj) == len(items))
    return obj


def invalid(_):
    raise ValueError("invalid number")


def parse(raw):
    data = json.loads(
        raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid
    )
    json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    return data


def read(path, limit=4 * 1024 * 1024):
    require(not path.is_symlink() and path.is_file())
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    require(len(raw) <= limit)
    return raw


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def stream_digest(stream):
    """按固定块读取，兼容 Python 3.10 并限制大制品核对的内存占用。"""
    value = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        value.update(block)
    return value.hexdigest()


def jar(path, names):
    """从最终 Spring Boot JAR 读取一次实际依赖，防止只比较 POM 或混用两套驱动。"""
    require(not path.is_symlink() and path.is_file())
    with path.open("rb") as stream:
        before = stream_digest(stream)
        with zipfile.ZipFile(stream) as z:
            libs = z.namelist()
            versions = {}
            for name in names:
                pattern = re.compile(
                    r"BOOT-INF/lib/"
                    + re.escape(name)
                    + r"-([0-9]+\.[0-9]+\.[0-9]+)\.jar"
                )
                candidates = [
                    item
                    for item in libs
                    if re.match(r"BOOT-INF/lib/" + re.escape(name) + r"-[0-9]", item)
                ]
                require(len(candidates) == 1)
                match = pattern.fullmatch(candidates[0])
                require(match)
                versions[name] = match[1]
        stream.seek(0)
        require(before == stream_digest(stream))
    return {"sha256": before, "versions": versions}


def components(knowledge, migrator, server):
    require(re.fullmatch(r"\d+\.\d+\.\d+", server))
    app = jar(
        knowledge,
        (
            "client",
            "grpc-core",
            "protobuf-java",
            "elasticsearch-java",
            "mysql-connector-j",
        ),
    )
    db = jar(migrator, ("flyway-core", "flyway-mysql", "mysql-connector-j"))
    client = app["versions"]["client"]
    c, s = (list(map(int, value.split("."))) for value in (client, server))
    issues = []
    if c[0] != s[0] or abs(c[1] - s[1]) > 1:
        issues.append("QDRANT_VERSION_GAP")
    if db["versions"]["flyway-core"] != db["versions"]["flyway-mysql"]:
        issues.append("FLYWAY_MODULE_MISMATCH")
    return {
        "knowledge": app,
        "migrator": db,
        "qdrantServer": server,
        "blocking": issues,
        "separateDriverChecks": app["versions"]["mysql-connector-j"]
        != db["versions"]["mysql-connector-j"],
        "scope": "PACKAGING",
        "productionDecision": "HOLD",
    }


def drill(source):
    """只采信现有严格复核器的成功输出，复核前后索引必须一致。"""
    index = source / "v9-migration.json"
    raw = read(index)
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            ROOT / "scripts/verify-v9-drill",
            "--require-current",
            source,
        ],
        timeout=120,
        capture_output=True,
        check=True,
        text=True,
    )
    require(read(index) == raw)
    batch = re.search(r"快照摘要 ([a-f0-9]{64})\s*\Z", result.stdout)
    require(batch)
    report = parse(raw)
    return {
        "scope": "ISOLATED",
        "productionDecision": "HOLD",
        "schema": report["schema"],
        "manifestDigest": digest(raw),
        "batchDigest": batch[1],
        "exports": len(report["exports"]),
        "faultMappings": sum(map(len, report["cases"].values())),
    }


def execution(record):
    """R2 独立核对平台合成任务实际状态和外写次数，拒绝布尔值伪装整数。"""
    expected = {
        "schema": "v9-execution/1",
        "scope": "SYNTHETIC",
        "production": "HOLD",
        "before": "RECEIVED",
        "after": "MANUAL_REVIEW",
        "error": "EXECUTION_DENIED",
        "writes": 0,
        "allowedWrites": 2,
        "allowedState": "READY",
        "legacy": "EXECUTION_REVIEW_REQUIRED",
        "timeout": "EXECUTION_UNAVAILABLE",
    }
    require(
        record == expected
        and type(record["writes"]) is int
        and type(record["allowedWrites"]) is int
    )
    return {"scope": "SYNTHETIC", "productionDecision": "HOLD", "verified": True}


def fields(obj, names):
    require(isinstance(obj, dict) and set(obj) == set(names.split()))


def date(value):
    require(isinstance(value, str) and value.endswith("Z"))
    # Python 3.10 不解析 Z，保留输入必须为 UTC 的约束，避免按本地时区比较审批期限。
    result = datetime.fromisoformat(value[:-1] + "+00:00")
    require(result.tzinfo is not None)
    return result


def review(candidate, registry, folder, now):
    """登记和签认来自独立保管方。校验对象为固定的脱敏结果文件，不读取报告指定的路径。"""
    fields(
        candidate,
        "schema candidate partitionRef platformCommit infraCommit artifactManifest policyRevision checks",
    )
    require(candidate["schema"] == "v9-readiness/1")
    for key in ("candidate", "partitionRef", "policyRevision"):
        require(ID.fullmatch(candidate[key]))
    for key in ("platformCommit", "infraCommit"):
        require(re.fullmatch("[a-f0-9]{40}", candidate[key]))
    require(HEX.fullmatch(candidate["artifactManifest"]))
    fields(registry, "schema candidateDigest runs reviews")
    require(registry["schema"] == "v9-register/1")
    fingerprint = digest(
        json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode()
    )
    require(registry["candidateDigest"] == fingerprint)
    require(
        isinstance(registry["runs"], dict) and isinstance(registry["reviews"], list)
    )
    require(isinstance(candidate["checks"], list))
    missing = {(p, s) for p, scopes in REQUIRED.items() for s in scopes}
    used = set()
    findings = []
    for check in candidate["checks"]:
        fields(check, "package scope runId inputManifest evidenceRef")
        pair = check["package"], check["scope"]
        run = check["runId"]
        require(pair in missing and ID.fullmatch(run) and run not in used)
        used.add(run)
        missing.remove(pair)
        ref = check["evidenceRef"]
        require(HEX.fullmatch(ref) and HEX.fullmatch(check["inputManifest"]))
        approval = registry["runs"].get(run)
        if not approval:
            findings.append([*pair, "UNREGISTERED"])
            continue
        fields(approval, "evidenceRef validUntil")
        if approval["evidenceRef"] != ref or date(approval["validUntil"]) <= now:
            findings.append([*pair, "INVALID_REGISTRATION"])
            continue
        path = folder / (ref + ".json")
        if not path.exists():
            findings.append([*pair, "MISSING_FILE"])
            continue
        raw = read(path)
        require(digest(raw) == ref)
        result = parse(raw)
        fields(
            result,
            "binding runId package scope inputManifest tests skipped failures unresolved substitutes status",
        )
        require(
            result["binding"] == {k: v for k, v in candidate.items() if k != "checks"}
        )
        require(all(check[k] == result[k] for k in check if k != "evidenceRef"))
        counts = [result[k] for k in ("tests", "skipped", "failures", "unresolved")]
        require(all(type(n) is int and n >= 0 for n in counts))
        require(type(result["substitutes"]) is bool)
        if (
            not counts[0]
            or any(counts[1:])
            or result["status"] != "PASS"
            or result["substitutes"]
        ):
            findings.append([*pair, "INCOMPLETE_OR_FAILED"])
    findings.extend([p, s, "MISSING_SCOPE"] for p, s in sorted(missing))
    reviewers, roles = set(), set()
    for entry in registry["reviews"]:
        fields(entry, "role reviewer candidateDigest validUntil approved")
        role = entry["role"]
        require(role in ROLES and role not in roles and ID.fullmatch(entry["reviewer"]))
        require(entry["reviewer"] not in reviewers)
        reviewers.add(entry["reviewer"])
        roles.add(role)
        if (
            entry["approved"] is not True
            or entry["candidateDigest"] != fingerprint
            or date(entry["validUntil"]) <= now
        ):
            findings.append(["R8", role, "INVALID_REVIEW"])
    findings.extend(["R8", role, "MISSING_REVIEW"] for role in sorted(ROLES - roles))
    return {
        "candidateDigest": fingerprint,
        "findings": findings,
        "eligibleForReview": not findings,
        "productionDecision": "HOLD",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("drill", "execution"):
        commands.add_parser(name).add_argument("source", type=Path)
    jars = commands.add_parser("components")
    jars.add_argument("knowledge", type=Path)
    jars.add_argument("migrator", type=Path)
    jars.add_argument("server")
    gate = commands.add_parser("review")
    for key in ("candidate", "register", "evidence"):
        gate.add_argument(key, type=Path)
    gate.add_argument(
        "--registry-sha256", required=True, help="从独立保管方另行取得的登记文件摘要"
    )
    args = parser.parse_args()
    try:
        if args.action == "drill":
            out = drill(args.source)
        elif args.action == "execution":
            out = execution(parse(read(args.source)))
        elif args.action == "components":
            out = components(args.knowledge, args.migrator, args.server)
        else:
            registry = read(args.register)
            require(digest(registry) == args.registry_sha256)
            out = review(
                parse(read(args.candidate)),
                parse(registry),
                args.evidence,
                datetime.now(timezone.utc),
            )
    except (
        OSError,
        ValueError,
        TypeError,
        OverflowError,
        RecursionError,
        zipfile.BadZipFile,
        subprocess.SubprocessError,
    ):
        print('{"error":"INVALID_EVIDENCE","productionDecision":"HOLD"}')
        return 2
    print(json.dumps(out, ensure_ascii=False))
    return int(bool(out.get("findings") or out.get("blocking")))


if __name__ == "__main__":
    sys.exit(main())
