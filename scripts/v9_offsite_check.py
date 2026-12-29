"""独立核对异地恢复证据。输入由批准方和独立监测方分别固定摘要。"""

import argparse
import re
import sys
from pathlib import Path

from v9_evaluation import (
    MAX_BYTES,
    array,
    canonical,
    digest,
    fields,
    integer,
    recovery,
    token,
)
from v9_readiness import digest as raw_digest
from v9_readiness import parse, read, require


def verify(plan, proof):
    """预期与观测分开，禁止在核验时访问源站或修改目标。"""
    fields(
        plan,
        "schema recovery sourceDomain targetDomain partition checkpointRef runId targetRate sustainSeconds maxAgeMs revocationThrough tombstoneThrough commits",
    )
    fields(
        proof,
        "runId manifest sourceDomain targetDomain partition checkpointRef observation readback network claims probes load revocationThrough tombstoneThrough",
    )
    require(plan["schema"] == "offsite-index/1" and proof["manifest"] == digest(plan))
    for k in ("runId", "sourceDomain", "targetDomain", "partition", "checkpointRef"):
        require(token(plan[k]) == proof[k])
    require(plan["sourceDomain"] != plan["targetDomain"])
    for k in ("revocationThrough", "tombstoneThrough"):
        require(integer(proof[k]) == integer(plan[k]))
    base = plan["recovery"]
    row = proof["observation"]
    report = recovery(base, {"manifest": digest(base), "rows": [row]})
    commits = array(plan["commits"], 100000)
    stores = set(row["stores"])
    last = 0
    for seq, entry in enumerate(commits, 1):
        fields(entry, "sequence committedAt stores")
        require(
            integer(entry["sequence"]) == seq and last <= integer(entry["committedAt"])
        )
        last = entry["committedAt"]
        refs = array(entry["stores"], len(stores), len(stores))
        require({item["name"] for item in refs} == stores)
        for item in refs:
            fields(item, "name nativePosition artifactRef count digest")
            token(item["nativePosition"])
            token(item["artifactRef"])
            integer(item["count"])
            require(re.fullmatch("[a-f0-9]{64}", item["digest"]))
    require(len(commits) == row["confirmedSeq"] and last == row["confirmedAt"])
    require(
        all(
            plan[k] == row["confirmedSeq"]
            for k in ("revocationThrough", "tombstoneThrough")
        )
    )
    expected = commits[integer(row["recoveredSeq"], 1, len(commits)) - 1]
    require(expected["committedAt"] == row["recoveredAt"])
    # 在共同业务点应用最高已确认的删除和撤权，再由独立来源逐键对账。
    require(set(proof["readback"]) == stores)
    for item in expected["stores"]:
        name = item["name"]
        store = row["stores"][name]
        require(store["expectedDigest"] == item["digest"])
        records = array(proof["readback"][name], 100000, 0)
        require(len(records) == item["count"])
        previous = ""
        for record in records:
            fields(record, "key digest")
            require(
                token(record["key"]) > previous
                and re.fullmatch("[a-f0-9]{64}", record["digest"])
            )
            previous = record["key"]
        require(digest(records) == store["digest"])
    require(row["failureAt"] - row["recoveredAt"] <= integer(plan["maxAgeMs"]))
    require(set(proof["network"]) == stores)
    for item in proof["network"].values():
        fields(item, "oldId newId attempts blocked successful")
        require(token(item["oldId"]) != token(item["newId"]))
        require(
            integer(item["attempts"], 1) == integer(item["blocked"])
            and integer(item["successful"]) == 0
        )
    require(
        {n["newId"] for n in proof["network"].values()}.isdisjoint(
            n["oldId"] for n in proof["network"].values()
        )
    )
    claims = array(proof["claims"], 10, 2)
    require(len({token(c["instance"]) for c in claims}) == len(claims))
    require(all(c["result"] in ("GRANTED", "DENIED") for c in claims))
    winners = [c for c in claims if c["result"] == "GRANTED"]
    require(len(winners) == 1)
    probes = proof["probes"]
    fields(probes, "current revoked deleted neighbor oldWriter restart replay")
    for name, item in probes.items():
        fields(item, "instance at outcome writes receipt")
        token(item["receipt"])
        require(item["instance"] == winners[0]["instance"])
        require(row["failureAt"] <= integer(item["at"]) <= row["fullCapacityAt"])
        require(
            item["outcome"]
            == ("OK" if name in ("current", "restart", "replay") else "DENY")
        )
        require(integer(item["writes"]) == 0)
    require(len({item["receipt"] for item in probes.values()}) == len(probes))
    require(probes["current"]["at"] == row["firstValidAt"])
    load = array(proof["load"], 86400)
    require(len(load) >= integer(plan["sustainSeconds"], 1))
    for i, s in enumerate(load):
        fields(s, "at succeeded errors backlog")
        require(integer(s["at"]) == row["fullCapacityAt"] - 1000 * (len(load) - 1 - i))
        require(
            s["at"] >= row["firstValidAt"]
            and integer(s["succeeded"]) >= integer(plan["targetRate"], 1)
        )
        require(
            integer(s["errors"]) == 0
            and integer(s["backlog"]) <= integer(load[0]["backlog"])
        )
    return dict(report, scope="OFFLINE", runId=plan["runId"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "proof"):
        parser.add_argument(name, type=Path)
        parser.add_argument("--" + name + "-pin", required=True)
    a = parser.parse_args()
    try:
        plan, proof = (read(f, MAX_BYTES) for f in (a.plan, a.proof))
        require(raw_digest(plan) == a.plan_pin and raw_digest(proof) == a.proof_pin)
        report = verify(parse(plan), parse(proof))
        print(canonical(report))
        return int(not report["passed"])
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OSError,
        RecursionError,
        OverflowError,
    ):
        print("恢复证据不完整或不一致，保持隔离", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
