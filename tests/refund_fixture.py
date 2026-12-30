"""退款测试店共享规则和证据。"""
from datetime import datetime
from refund_policy import ZONE, digest

SWITCH = int(datetime(2027, 1, 1, tzinfo=ZONE).timestamp())
SCOPE = dict(policy="returns", scope="clothing", conditionDigest=digest(["A", "clothing"]), view="v1")


def rule(version, days, start, end):
    result = dict(SCOPE, version=version, days=days, groups={}, start=start, end=end, status="ACTIVE", channel="ORIGINAL")
    hits = []
    for group, facts in (("limit", dict(category="clothing", deadline=str(days))),
                         ("except", dict(opened_exception="CUSTOM_EXCLUDED")), ("channel", dict(channel="ORIGINAL"))):
        proof = dict(group=group, facts=facts, span=group, sourceDigest=digest([version, group]))
        result["groups"][group] = digest(proof)
        hits.append(dict(proof, **SCOPE, tokens=4, verified=True, degraded=False, allowed=True, policyVersion=version))
    return result, hits
