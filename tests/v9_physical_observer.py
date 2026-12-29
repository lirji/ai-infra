"""按 Java 写入检查点驱动隔离物理夹具。身份、向量和映射均为合成数据。"""

import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from unittest.mock import patch

from v9_empty_indexes import indexes
from v9_readiness import require


def observe(bridge, pair, stores, stop, after, receipt):
    steps = (
        "manual-VECTOR",
        "manual-AUTHORIZATION",
        "manual-REGISTRY",
        "transferred-VECTOR",
    )
    if after:
        steps += ("transferred-AUTHORIZATION",)
    for name in steps:
        while not (bridge / name).exists():
            if stop.wait(0.05):
                return False
        doc, sink = name.split("-")
        if sink == "VECTOR":
            number = 1 if doc == "manual" else 2
            point = {"id": number, "vector": [1.0, 1.0], "payload": {"document": doc}}
            response = pair.call(
                "q", "/collections/v9/points?wait=true", {"points": [point]}, "PUT"
            )
            require(response["result"]["status"] == "completed")
        elif sink == "AUTHORIZATION":
            updates = []
            for kind, obj, relation, subject, user in (
                ("document", "unit_manual", "owner", "user", "alice"),
                ("document", "unit_manual", "home_dept", "department", "unit_sales"),
                ("document", "unit_manual", "parent_space", "space", "unit_default"),
                ("department", "unit_sales", "member", "user", "bob"),
            ):
                if doc != "manual" and kind == "department":
                    continue
                if kind == "document":
                    obj = "unit_" + doc
                updates.append(
                    {
                        "operation": "OPERATION_CREATE",
                        "relationship": {
                            "resource": {"objectType": kind, "objectId": obj},
                            "relation": relation,
                            "subject": {
                                "object": {"objectType": subject, "objectId": user}
                            },
                        },
                    }
                )
            request = {"updates": updates}
            if doc == "transferred":
                # 夹具独占写者。不存在任何旧关系才允许创建，禁止覆盖旧主体的授权。
                direct(stores, False)
                request["optionalPreconditions"] = [{
                    "operation":"OPERATION_MUST_NOT_MATCH",
                    "filter":{"resourceType":"document","optionalResourceId":"unit_transferred"},
                }]
            token = stores.api("relationships/write", request)["writtenAt"]["token"]
            require(token)
            if doc == "transferred":
                receipt.update(writtenAt=token,added=[u["relationship"] for u in updates])
                (bridge/"delta.json").write_text(json.dumps(receipt))
        else:
            check(pair, stores, 1)
        (bridge / (name + ".ack")).touch()
    return True


def direct(stores, after):
    # view 不覆盖兼容关系。全量流式读取，禁止出现额外文档关系或隐蔽的旧 parent_space。
    body = {
        "consistency": {"fullyConsistent": True},
        "relationshipFilter": {"resourceType": "document"},
    }
    req = urllib.request.Request(
        stores.url + "relationships/read",
        json.dumps(body).encode(),
        {"Authorization": "Bearer " + stores.key, "Content-Type": "application/json"},
    )
    rows = []
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        req, timeout=10
    ) as stream:
        for line in stream:
            rel = json.loads(line)["result"]["relationship"]
            require(rel["resource"]["objectType"] == "document")
            obj = rel["subject"]["object"]
            rows.append(
                (
                    rel["resource"]["objectId"],
                    rel["relation"],
                    obj["objectType"],
                    obj["objectId"],
                )
            )
    expected = []
    for doc in ("unit_manual", "unit_transferred") if after else ("unit_manual",):
        expected.extend(
            [
                (doc, "home_dept", "department", "unit_sales"),
                (doc, "owner", "user", "alice"),
                (doc, "parent_space", "space", "unit_default"),
            ]
        )
    require(sorted(rows) == sorted(expected))


def check(pair, stores, count, after=False):
    direct(stores, after)
    result = pair.call(
        "q",
        "/collections/v9/points/query",
        {"query": [1.0, 1.0], "limit": 3, "with_payload": True},
    )
    docs = ("manual", "transferred")
    require(
        sorted((p["id"], p["payload"]["document"]) for p in result["result"]["points"])
        == list(enumerate(docs[:count], 1))
    )
    for doc in docs:
        for user in ("alice", "bob", "neighbor"):
            result = stores.api(
                "permissions/check",
                {
                    "resource": {"objectType": "document", "objectId": "unit_" + doc},
                    "subject": {"object": {"objectType": "user", "objectId": user}},
                    "permission": "view",
                    "consistency": {"fullyConsistent": True},
                },
            )
            allowed = (after or doc == "manual") and user != "neighbor"
            require(
                result["permissionship"]
                == (
                    "PERMISSIONSHIP_HAS_PERMISSION"
                    if allowed
                    else "PERMISSIONSHIP_NO_PERMISSION"
                )
            )


def reconcile_fixture(pair, stores, bridge, receipt):
    """仅在单写者临时实例中验证增量核销。先读回，再按原三元组附带前置条件删除。"""
    require(receipt and json.loads((bridge/"delta.json").read_text()) == receipt)
    require(len(receipt["added"]) == 3)
    direct(stores, True)
    request = {"updates": [], "optionalPreconditions": []}
    for rel in receipt["added"]:
        require(rel["resource"] == {"objectType":"document","objectId":"unit_transferred"})
        who = rel["subject"]["object"]
        request["optionalPreconditions"].append({
            "operation":"OPERATION_MUST_MATCH",
            "filter":{"resourceType":"document","optionalResourceId":"unit_transferred",
                      "optionalRelation":rel["relation"],
                      "optionalSubjectFilter":{"subjectType":who["objectType"],"optionalSubjectId":who["objectId"]}},
        })
        request["updates"].append({"operation":"OPERATION_DELETE","relationship":rel})
    # 模拟写后丢响应。重新取全量关系和两组 view 结果，不重放删除。
    stores.api("relationships/write", request)
    check(pair, stores, 2, False)


@contextmanager
def physical(bridge, auth, platform, after):
    with (
        patch.dict(os.environ, PLATFORM=str(platform), V9_AUTH_ROOT=str(auth)),
        indexes(True) as (pair, _, stores),
    ):
        pair.call(
            "q",
            "/collections/v9",
            {"vectors": {"size": 2, "distance": "Cosine"}},
            "PUT",
        )
        stop = Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            receipt = {}
            pending = pool.submit(observe, bridge, pair, stores, stop, after, receipt)
            try:
                yield
            finally:
                stop.set()
                done = pending.result(timeout=35)
            require(done)
        check(pair, stores, 2, after)
        if after:
            reconcile_fixture(pair, stores, bridge, receipt)
