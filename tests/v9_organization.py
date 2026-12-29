"""从两份已提交代码启动临时授权与网关、入库测试。真实 HTTP，合成身份和写入观察器。"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from v9_physical_observer import physical
from v9_readiness import parse, read, require


def checkout(repo, revision, out):
    require(re.fullmatch("[a-f0-9]{7,40}", revision))
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", revision + "^{commit}"], cwd=repo, text=True
    ).strip()
    require(re.fullmatch("[a-f0-9]{40}", commit))
    out.mkdir()
    with tempfile.TemporaryFile() as stream:
        subprocess.run(["git", "archive", commit], cwd=repo, stdout=stream, check=True)
        stream.seek(0)
        subprocess.run(["tar", "-xf", "-"], cwd=out, stdin=stream, check=True)
    return commit


def validate(record, after):
    expected = {
        "schema": "v9-remote-execution/1",
        "scope": "ISOLATED",
        "production": "HOLD",
        "control": "READY",
        "controlWrites": ["VECTOR", "AUTHORIZATION", "REGISTRY"],
        "transfer": "MANUAL_REVIEW",
        "transferWrites": ["VECTOR"],
        "error": "EXECUTION_DENIED",
        "reclaimed": True,
        "snapshotPreserved": True,
    }
    if after:
        del expected["reclaimed"]
        expected.update(
            retryBlocked=True,
            error="EXECUTION_RECONCILE",
            transferWrites=["VECTOR", "AUTHORIZATION"],
        )
    require(
        record == expected
        and record["retryBlocked" if after else "reclaimed"] is True
        and record["snapshotPreserved"] is True
    )


def run(args, root):
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "JAVA_HOME", "LANG", "TMPDIR", "DOCKER_CONTEXT")
        if k in os.environ
    }
    auth = root / "authority"
    platform = root / "platform"
    commits = {
        "authorityCommit": checkout(args.auth, args.authority_commit, auth),
        "platformCommit": checkout(args.platform, args.platform_commit, platform),
    }
    bridge = root / "fixture"
    bridge.mkdir(mode=0o700)
    ready = bridge / "ready.json"
    # 临时票据、测试日志和 Maven 报告只留在本轮私有目录，绝不作为运行结果归档。
    after = args.after_relation
    env["V9_AFTER_RELATION"] = "true" if after else "false"
    env["V9_PHYSICAL_FIXTURE"] = "true"
    with (
        physical(bridge, auth, platform, after),
        (root / "fixture.log").open("wb") as log,
    ):
        service = subprocess.Popen(
            [sys.executable, "-B", "deploy/test-knowledge-execution.py", str(bridge)],
            cwd=auth,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 260
            while not ready.is_file():
                require(service.poll() is None and time.monotonic() < deadline)
                time.sleep(0.25)
            env["V9_AUTH_READY"] = str(ready)
            for module, test in (
                ("edge-gateway", "KnowledgeIntentGatewayTest"),
                ("knowledge-service", "RemoteExecutionV9Test"),
            ):
                print("验证", module, file=sys.stderr, flush=True)
                subprocess.run(
                    [
                        "mvn",
                        "-B",
                        "-o",
                        "-pl",
                        module,
                        "-am",
                        "test",
                        "-Dtest=" + test,
                        "-Dsurefire.failIfNoSpecifiedTests=false",
                    ],
                    cwd=platform,
                    env=env,
                    check=True,
                    timeout=130,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
                require((platform / module / "target" / "surefire-reports").is_dir())
                require((bridge / "intents.json").is_file())
            require((bridge / "transferred").is_file())
            record = parse(read(bridge / "result.json"))
            validate(record, after)
        finally:
            (bridge / "stop").touch()
            require(service.wait(timeout=300) == 0)
    return {
        **commits,
        "observation": record,
        "physical": {
            "qdrantPoints": 2,
            "spiceAllows": 4 if after else 2,
            "spiceDenials": 2 if after else 4,
            "unregisteredRelations": 3 if after else 0,
        },
        "afterFixtureReconciliation": {
            "removedByExactDelta":3,"unregisteredRelations":0,"spiceAllows":2,
            "spiceDenials":4,"qdrantPoints":2,
        } if after else None,
        "substitutes": ["identity", "sinkAdapters", "registryPersistence"],
        "productionDecision": "HOLD",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--after-relation",
        action="store_true",
        help="在写关系后调岗并检查未决关系和重试阻断",
    )
    parser.add_argument("authority_commit")
    parser.add_argument("platform_commit")
    parser.add_argument("--auth", type=Path, default=Path("../LLM/auth-platform"))
    parser.add_argument(
        "--platform", type=Path, default=Path("../LLM/langchain4j-platform")
    )
    os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory() as folder:
            print(json.dumps(run(parser.parse_args(), Path(folder))))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": type(exc).__name__, "productionDecision": "HOLD"}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
