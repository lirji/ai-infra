"""同一文档的所有写者必须共同遵守版本协议。仅供隔离实例联验。"""

from uuid import uuid4

from v9_readiness import require

SCHEMA = """
definition knowledge_revision {}
definition knowledge_guard {
 relation current: knowledge_revision
}
"""


def change(document, previous, updates):
    """原子切换版本，阻断同一关系撤销再授予后的旧请求。"""
    require(updates and len(updates) <= 100)
    revision = uuid4().hex
    request = {"updates": list(updates), "optionalPreconditions": []}

    def guard(value):
        return {
            "resource": {"objectType": "knowledge_guard", "objectId": document},
            "relation": "current",
            "subject": {
                "object": {"objectType": "knowledge_revision", "objectId": value}
            },
        }

    def condition(rel, exists):
        obj = rel["resource"]
        f = {"resourceType": obj["objectType"], "optionalResourceId": obj["objectId"]}
        if exists:
            who = rel["subject"]["object"]
            f.update(
                optionalRelation=rel["relation"],
                optionalSubjectFilter={
                    "subjectType": who["objectType"],
                    "optionalSubjectId": who["objectId"],
                },
            )
        request["optionalPreconditions"].append(
            {
                "operation": "OPERATION_MUST_MATCH"
                if exists
                else "OPERATION_MUST_NOT_MATCH",
                "filter": f,
            }
        )

    for update in updates:
        rel = update["relationship"]
        require(rel["resource"] == {"objectType": "document", "objectId": document})
        require(
            set(rel) == {"resource", "relation", "subject"}
            and set(rel["subject"]) == {"object"}
        )
        require(update["operation"] in ("OPERATION_DELETE", "OPERATION_CREATE"))
        if previous is None:
            require(update["operation"] == "OPERATION_CREATE")
        elif update["operation"] == "OPERATION_DELETE":
            condition(rel, True)
    if previous is None:
        condition(rel, False)
    else:
        require(type(previous) is str and len(previous) == 32)
        request["updates"].append(
            {"operation": "OPERATION_DELETE", "relationship": guard(previous)}
        )
    condition(guard(previous), previous is not None)
    request["updates"].append(
        {"operation": "OPERATION_CREATE", "relationship": guard(revision)}
    )
    return request, revision


def fingerprint(caller, tenant, request):
    """按协议顺序封装补偿意图。审批和审计另行绑定该摘要。"""
    from hashlib import sha256
    from uuid import UUID

    from v9_evaluation import fields, integer, token

    names = "opId originalOpId reference originalRequestHash expectedGuard deltaDigest fence approvalRef auditRef expiresAt"
    fields(request, names)
    for key in ("opId", "originalOpId"):
        require(str(UUID(token(request[key]))) == request[key])
    require(request["opId"] != request["originalOpId"])
    for key in ("fence", "expiresAt"):
        integer(request[key], 1)
    values = [token(caller), token(tenant)]
    for key in names.split():
        if key not in ("approvalRef", "auditRef"):
            values.append(
                str(request[key])
                if key in ("fence", "expiresAt")
                else token(request[key])
            )
    result = sha256()
    for value in values:
        raw = value.encode()
        result.update(len(raw).to_bytes(4, "big"))
        result.update(raw)
    return result.hexdigest()


def compensate(caller, tenant, request, record, approval, audit, now):
    """从受信登记重建精确增量。外部适配器必须独立取得审批、预审计和当前隔离状态。"""
    from v9_evaluation import digest, integer, token

    expected = fingerprint(caller, tenant, request)
    require(record["state"] == "QUARANTINED" and record["exclusive"] is True)
    require(record["tenant"] == tenant and record["executor"] == caller)
    require(
        record["opId"] == request["originalOpId"]
        and record["requestHash"] == request["originalRequestHash"]
    )
    require(
        record["reference"] == request["reference"]
        and integer(record["fence"]) == request["fence"]
    )
    require(
        record["revision"] == request["expectedGuard"]
        and integer(now) < request["expiresAt"]
    )
    require(request["approvalRef"] != request["auditRef"])
    for key, receipt in (("approvalRef", approval), ("auditRef", audit)):
        require(
            token(request[key]) == receipt["reference"]
            and receipt["fingerprint"] == expected
        )
        require(
            receipt["valid"] is True
            and integer(receipt["expiresAt"]) >= request["expiresAt"]
        )
    require(len({caller, token(approval["actor"]), token(audit["actor"])}) == 3)
    require(digest(record["added"]) == request["deltaDigest"])
    return change(
        record["document"],
        record["revision"],
        [
            {"operation": "OPERATION_DELETE", "relationship": rel}
            for rel in record["added"]
        ],
    )
