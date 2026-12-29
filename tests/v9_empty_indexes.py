"""可选隔离演练，源端关闭后只用合成备份与尾部删除在全新 Qdrant、ES 重建。
不使用常驻容器、宿主卷、外部模型或凭据。临时服务仅绑定回环地址。
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

from chunking_v9_physical import timeline

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from v9_operations import (
    Request,
    Snapshot,
    approve,
    database,
    encode,
    execute,
    initialize,
    require,
    route,
)

DOCKER = ["docker", "--context", "desktop-linux"]


def docker(*args):
    return subprocess.check_output([*DOCKER, *args], timeout=100, text=True).strip()


class LocalEndpoints:
    def __init__(self, qdrant, elastic):
        self.urls = {"q": qdrant, "es": elastic}
        self.client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, service, path, data=None, method=None):
        request = urllib.request.Request(
            self.urls[service] + path,
            None if data is None else json.dumps(data).encode(),
            {"Content-Type": "application/json"},
            method=method,
        )
        with self.client.open(request, timeout=10) as response:
            return json.load(response)

    def empty(self):
        require(not self.call("q", "/collections")["result"]["collections"], "EXISTING_COLLECTION")
        require(not self.call("es", "/_cat/indices/v9-*?format=json"), "EXISTING_INDEX")

    def rebuild(self, rows):
        self.empty()
        self.call("q", "/collections/v9", {"vectors": {"size": 2, "distance": "Cosine"}}, "PUT")
        self.call(
            "es",
            "/v9-test",
            {"mappings": {"properties": {"sentence": {"type": "text", "analyzer": "smartcn"}}}},
            "PUT",
        )
        for doc, row in rows.items():
            point = {"id": int(doc[1:]), "vector": [1.0, float(row["version"])], "payload": row}
            self.call("q", "/collections/v9/points?wait=true", {"points": [point]}, "PUT")
            self.call("es", f"/v9-test/_doc/{doc}?refresh=true", row, "PUT")

    def matches(self, rows):
        # 同时核对全量盘点及真实检索，禁止孤立点或旧版命中。
        result = self.call(
            "q", "/collections/v9/points/scroll", {"limit": 10, "with_payload": True, "with_vector": True}
        )["result"]
        points = result["points"]
        if result["next_page_offset"] or len(points) != len(rows):
            return False
        for item in points:
            doc = "d" + str(item["id"])
            if doc not in rows or rows[doc] != item["payload"]:
                return False
            x, y = item["vector"]
            if not x > 0 or abs(y / x - rows[doc]["version"]) > 0.0001:
                return False
        hit = self.call(
            "q", "/collections/v9/points/query", {"query": [1.0, 3.0], "limit": 1, "with_payload": True}
        )["result"]["points"]
        if not hit or hit[0]["payload"] != rows["d1"]:
            return False
        for clause in ({"match_all": {}}, {"match": {"sentence": "退货"}}):
            response = self.call("es", "/v9-test/_search", {"query": clause, "track_total_hits": True})
            hits = response["hits"]
            if (
                response["timed_out"]
                or response["_shards"]["failed"]
                or hits["total"]["value"] != len(rows)
                or {hit["_id"]: hit["_source"] for hit in hits["hits"]} != rows
            ):
                return False
        return True


@contextmanager
def indexes(full):
    instance = uuid.uuid4().hex
    names = ["-q", "-es"]
    urls, ids = [], []

    def run(name, image, options, env=None, command=()):
        env = env or {}
        flags = [item for key in env for item in ("-e", key)]
        cid = subprocess.check_output(
            [
                *DOCKER,
                "run",
                "--name",
                "v9-empty-" + instance + name,
                "--label",
                "v9.empty=" + instance,
                "--pull",
                "never",
                "--rm",
                "-d",
                *options,
                *flags,
                image,
                *command,
            ],
            env={**os.environ, **env},
            text=True,
            timeout=100,
        ).strip()
        ids.append(cid)
        return cid

    try:
        for name, port, image, options in (
            (names[0], 6333, "qdrant/qdrant:v1.19.2", ["-e", "QDRANT__TELEMETRY_DISABLED=true"]),
            (
                names[1],
                9200,
                "dev-infra/lc4j-elasticsearch:8.15.3-smartcn",
                [
                    "-e",
                    "discovery.type=single-node",
                    "-e",
                    "xpack.security.enabled=false",
                    "-e",
                    "ingest.geoip.downloader.enabled=false",
                    "-e",
                    "ES_JAVA_OPTS=-Xms512m -Xmx512m -XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1",
                ],
            ),
        ):
            cid = run(name, image, ["-p", f"127.0.0.1::{port}", *options])
            endpoint = docker("port", cid, f"{port}/tcp")
            require(endpoint.startswith("127.0.0.1:") and endpoint[10:].isdigit(), "NON_LOCAL")
            urls.append("http://" + endpoint)
        stores = None
        if full:
            from v9_store_fixture import StoreFixture

            stores = StoreFixture(run, DOCKER)
        pair = LocalEndpoints(*urls)
        # 多个隔离栈共享 Docker Desktop 时，慢启动单独设界，不放宽业务校验。
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            try:
                pair.empty()
                break
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                time.sleep(1)
        else:
            raise TimeoutError("空实例未就绪")
        yield pair, tuple(ids), stores
    finally:
        owned = docker("ps", "-aq", "--no-trunc", "--filter", "label=v9.empty=" + instance).splitlines()
        if owned:
            docker("stop", "-t", "5", *owned)
        # Docker Desktop 在 stop 返回后仍可能异步释放匿名卷与容器记录。
        for _ in range(30):
            if not docker("ps", "-aq", "--filter", "label=v9.empty=" + instance):
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("SOURCE_NOT_STOPPED")


def main(root, full):
    events, live, deleted, writes = timeline()
    backup = root / "backup.json"
    data = {
        "base": events[:-1],
        "delta": events[-1:],
        "grants": [("owner", "d1"), ("ex", "d1"), ("owner", "d4")],
        "revoked": [("ex", "d1")],
    }
    snapshot = Snapshot(**{k: tuple(v) for k, v in data.items()})
    originals = {
        doc: {"id": doc, "version": version, "sentence": "退货期限以原单为准"}
        for doc, version in (("d1", 3), ("d4", 1))
    }
    with indexes(full) as (source, prior, stores):
        if stores:
            stores.rebuild(originals, snapshot.grants)
            require(stores.matches(originals, snapshot.grants), "SOURCE_STORES")
        source.rebuild(originals)
        require(source.matches(originals), "SOURCE_MISMATCH")
        backup.write_text(json.dumps([data, originals]))
    # 此时两个源实例都已被移除。增量删除 d4，单独的撤权记录去掉 ex。
    started = time.monotonic()
    restored, objects = json.loads(backup.read_bytes())
    recovered = Snapshot(
        tuple(restored["base"]),
        tuple(restored["delta"]),
        tuple(map(tuple, restored["grants"])),
        tuple(map(tuple, restored["revoked"])),
    )
    require(recovered.manifest() == snapshot.manifest(), "MANIFEST")
    state = recovered.replay()
    require(
        (state["live"], set(state["deleted"]), state["tasks"], state["allowed"])
        == (live, deleted, writes, [("owner", "d1")]),
        "DRIFT",
    )
    expected = {doc: originals[doc] for doc in live}
    control = root / "control"
    initialize(control, snapshot)
    with database(control / "authority") as db, db:
        db.execute("UPDATE checkpoint SET isolated=1")
    with indexes(full) as (target, current, stores):
        require(not set(prior).intersection(current), "REUSED_INSTANCE")
        rows = {doc: objects[doc] for doc in state["live"]}
        target.rebuild(rows)
        if stores:
            stores.rebuild(rows, state["allowed"])

        def verify(instance):
            if (
                instance != "copy-a"
                or not target.matches(expected)
                or (stores and not stores.matches(expected, state["allowed"]))
            ):
                return None
            return snapshot.manifest()

        def advance(op, action):
            q = Request(
                "synthetic",
                op,
                op,
                action,
                "copy-a",
                route(control),
                snapshot.manifest(),
                time.time_ns() + 60_000_000_000,
                "operator",
                "reviewer",
                "requester",
                1,
            )
            approve(control, q, "reviewer")
            return execute(control, q, "operator", verify)

        require(advance("claim", "RESTORE") == "SUCCEEDED", "CLAIM")
        target.call("es", "/v9-test/_doc/d4?refresh=true", originals["d4"], "PUT")
        require(
            advance("fail", "RESUME_READ") == "REJECTED" and route(control)[4] == "SUSPENDED",
            "STALE_INDEX_VISIBLE",
        )
        target.call("es", "/v9-test/_doc/d4?refresh=true", method="DELETE")
        if stores:
            # 各次审批绑定不同操作号。上一失败不能产生任何短暂可读窗口。
            def deny(op):
                require(advance(op, "RESUME_READ") == "REJECTED" and route(control)[4] == "SUSPENDED", op)

            stores.query("UPDATE RAG_GRAPH_GENERATION_EDGE SET DELETED=1")
            deny("missing-graph-edge")
            stores.query("UPDATE RAG_GRAPH_GENERATION_EDGE SET DELETED=0")
            stores.mc("pipe", "v9/evidence/d1", data="corrupt")
            deny("broken-object")
            stores.mc("pipe", "v9/evidence/d1", data=encode(rows["d1"]))
            stale = stores.relations({}, [("ex", "d1")])[0]
            stores.api(
                "relationships/write", {"updates": [{"operation": "OPERATION_CREATE", "relationship": stale}]}
            )
            deny("revoked-user")
            stores.api(
                "relationships/write", {"updates": [{"operation": "OPERATION_DELETE", "relationship": stale}]}
            )
        require(
            advance("resume", "RESUME_READ") == "SUCCEEDED"
            and route(control) == ("G0", 107, 15, 9, "OPEN")
            and verify("copy-a") == snapshot.manifest(),
            "OPEN",
        )
        elapsed = round((time.monotonic() - started) * 1000)
    print(
        json.dumps(
            {
                "scope": "ISOLATED_INDEX_REBUILD",
                "production": "HOLD",
                "sequence": state["sequence"],
                "graphObjectIam": full,
                "sourceStopped": True,
                "instancesReused": 0,
                "qdrantHits": 1,
                "elasticHits": 1,
                "deleted": len(deleted),
                "tasks": writes,
                "staleRejected": True,
                "blocked": ["stale-es"]
                + (["missing-graph-edge", "broken-object", "revoked-user"] if full else []),
                "elapsedMs": elapsed,
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true", help="同时从空 MySQL、MinIO 与 SpiceDB 重建")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        main(Path(folder), args.full)
