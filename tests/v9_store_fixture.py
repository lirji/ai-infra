"""R5 从合成的受控备份重建物理对象、图边与授权关系。仅由 v9_empty_indexes.py 创建。"""

import json
import os
import secrets
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.error import URLError

from v9_operations import digest, encode, require


class StoreFixture:
    """MySQL 和 MinIO 无网络，SpiceDB 只发布随机回环端口。"""

    def __init__(self, run, docker):
        self.docker = docker
        llm = Path(__file__).resolve().parents[2] / "LLM"
        platform = Path(os.getenv("PLATFORM", llm / "langchain4j-platform"))
        auth = Path(os.getenv("V9_AUTH_ROOT", llm / "auth-platform"))
        self.sql = (
            platform
            / "database-migrations/src/main/resources/db/migration/knowledge-graph"
            / "V4__generation_evidence_edges.sql"
        ).read_text()
        from v9_relation_guard import SCHEMA
        schema = (auth / "auth-platform-core/src/main/resources/schemas/knowledge.zed").read_text() + SCHEMA
        self.mysql = run(
            "mysql",
            "mysql:8.4",
            ["--network", "none"],
            {"MYSQL_ROOT_PASSWORD": secrets.token_hex(24), "MYSQL_DATABASE": "v9"},
        )
        self.minio = run(
            "s3",
            "quay.io/minio/minio:latest",
            ["--network", "none"],
            {"MINIO_ROOT_USER": secrets.token_hex(8), "MINIO_ROOT_PASSWORD": secrets.token_hex(24)},
            ["server", "/data"],
        )
        self.key = secrets.token_hex(24)
        spice = run(
            "auth",
            "authzed/spicedb:v1.56.2",
            ["-p", "127.0.0.1::8443"],
            {"SPICEDB_GRPC_PRESHARED_KEY": self.key},
            [
                "serve",
                "--datastore-engine",
                "memory",
                "--http-enabled",
                "--http-addr=:8443",
                "--telemetry-endpoint=",
            ],
        )
        endpoint = subprocess.check_output([*docker, "port", spice, "8443/tcp"], text=True, timeout=60).strip()
        require(endpoint.startswith("127.0.0.1:") and endpoint[10:].isdigit(), "LOCAL_ONLY")
        self.url = "http://" + endpoint + "/v1/"
        for _ in range(100):
            try:
                # MySQL 初始化阶段的临时服务器使用 socket，强制回环 TCP 等待正式实例。
                require(self.query("SHOW TABLES") == "" and not self.mc("ls", "v9"), "NON_EMPTY")
                self.api("schema/write", {"schema": schema})
                break
            except (subprocess.CalledProcessError, URLError, ConnectionError):
                time.sleep(1)
        else:
            raise TimeoutError("临时备份目标未就绪")
        self.query(self.sql)
        self.mc("mb", "v9/evidence")
        self.mc("version", "enable", "v9/evidence")

    def query(self, sql):
        cmd = [
            *self.docker,
            "exec",
            "-i",
            self.mysql,
            "sh",
            "-ceu",
            'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -h127.0.0.1 -uroot -NB v9',
        ]
        return subprocess.check_output(cmd, input=sql, text=True, stderr=subprocess.PIPE, timeout=60).strip()

    def mc(self, *args, data=None):
        cmd = [
            *self.docker,
            "exec",
            "-i",
            self.minio,
            "sh",
            "-ceu",
            'export MC_HOST_v9="http://$MINIO_ROOT_USER:$MINIO_ROOT_PASSWORD@127.0.0.1:9000"; exec mc "$@"',
            "mc",
            *args,
        ]
        return subprocess.check_output(cmd, input=data, text=True, stderr=subprocess.PIPE, timeout=60).strip()

    def api(self, path, data):
        request = urllib.request.Request(
            self.url + path,
            json.dumps(data).encode(),
            {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
        )
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as response:
            return json.load(response)

    @staticmethod
    def edge(row):
        return [
            digest(row),
            "private-a",
            "G0",
            digest("synthetic"),
            digest([row["id"], row["version"]]),
            digest(row["id"]),
            digest("source"),
            digest(row["sentence"]),
        ]

    @staticmethod
    def resource(kind, identifier):
        return {"objectType": kind, "objectId": identifier}

    def relations(self, rows, grants):
        links = [
            ("document", "a_" + doc, "owner" if actor == "owner" else "viewer", "user", actor)
            for actor, doc in grants
        ]
        links += [("document", "a_" + doc, "home_dept", "department", "a_sales") for doc in rows]
        links.append(("department", "a_sales", "member", "user", "member"))
        return [
            {
                "resource": self.resource(kind, obj),
                "relation": rel,
                "subject": {"object": self.resource(target, sub)},
            }
            for kind, obj, rel, target, sub in links
        ]

    def rebuild(self, rows, grants):
        for doc, row in rows.items():
            self.mc("pipe", "v9/evidence/" + doc, data=encode(row))
            # 此演练只拼接固定的测试租户、代次和按测试输入计算出的十六进制摘要。
            values = ",".join("'" + v + "'" for v in self.edge(row))
            self.query("INSERT INTO RAG_GRAPH_GENERATION_EDGE VALUES(" + values + ",0)")
        self.api(
            "relationships/write",
            {
                "updates": [
                    {"operation": "OPERATION_CREATE", "relationship": rel} for rel in self.relations(rows, grants)
                ]
            },
        )

    def matches(self, rows, grants):
        objects = self.mc("ls", "--json", "v9/evidence").splitlines()
        if sorted(json.loads(line)["key"] for line in objects) != sorted(rows):
            return False
        for doc, row in rows.items():
            if self.mc("cat", "v9/evidence/" + doc) != encode(row):
                return False
        edges = self.query("SELECT * FROM RAG_GRAPH_GENERATION_EDGE ORDER BY EDGE_ID").splitlines()
        if edges != sorted("\t".join(self.edge(row) + ["0"]) for row in rows.values()):
            return False
        for doc in ("d1", "d2", "d3", "d4"):
            for actor in ("owner", "member", "ex", "neighbor"):
                expected = doc in rows and (actor == "member" or (actor, doc) in grants)
                result = self.api(
                    "permissions/check",
                    {
                        "consistency": {"fullyConsistent": True},
                        "resource": self.resource("document", "a_" + doc),
                        "permission": "view",
                        "subject": {"object": self.resource("user", actor)},
                    },
                )
                if result["permissionship"] != (
                    "PERMISSIONSHIP_HAS_PERMISSION" if expected else "PERMISSIONSHIP_NO_PERMISSION"
                ):
                    return False
        return True
