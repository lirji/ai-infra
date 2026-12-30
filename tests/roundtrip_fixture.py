"""受控往返须零遗漏，沿用原恢复门槛且第二程重新隔离。"""

from copy import deepcopy

import iteration_execution
from expansion_review import digest


def fixture():
    first, p = iteration_execution.Execution().offsite_fixture()
    first["commits"].pop()
    first["revocationThrough"] = first["tombstoneThrough"] = p["revocationThrough"] = p["tombstoneThrough"] = 9
    p["manifest"] = digest(first)
    p["observation"].update(confirmedSeq=9, confirmedAt=90)
    second, q = deepcopy((first, p))
    second["commits"].append(dict(second["commits"][-1], sequence=10, committedAt=220))
    second["commits"].append(dict(second["commits"][-1], sequence=11, committedAt=1295))
    for item in (second, q):
        item.update(
            sourceDomain="b",
            targetDomain="a",
            runId="return",
            checkpointRef="p11",
            tombstoneThrough=11,
            revocationThrough=11,
        )
    for item in (second["recovery"], q["observation"]):
        item.update(source="standby", destination="primary")
    q["manifest"] = digest(second)
    q["observation"].update(
        failureAt=1300,
        confirmedAt=1295,
        recoveredAt=1295,
        confirmedSeq=11,
        recoveredSeq=11,
        firstValidAt=1400,
        fullCapacityAt=2400,
    )
    for item in q["observation"]["stores"].values():
        item["through"] = 11
    for item in q["probes"].values():
        item.update(at=1400, receipt="q" + item["receipt"])
    for item in q["load"]:
        item["at"] += 1200
    plan = {"epoch": 1, "maxWriteMs": 120, "maxCapacityMs": 1100, "outbound": first, "inbound": second}
    legs = []
    for i, proof in enumerate((p, q)):
        fences = {
            k: {"receipt": k + str(i), "epoch": i + 1, "writes": 0}
            for k in ["gateway", "jobs", "workflow", "billing", "budget", "domain"]
        }
        legs.append(
            {
                "proof": proof,
                "epoch": i + 2,
                "fencedAt": 150 + i * 1200,
                "fences": fences,
                "pending": 0,
                "firstWriteAt": 220 + i * 1200,
                "writeReceipt": "write" + str(i),
                "writes": 1,
                "approval": "approval" + str(i),
                "accountDeltaNano": 0,
            }
        )
    faults = [
        {"reason": k, "at": t, "receipt": k, "newWrites": 0, "repeatedCharges": 0, "sourceReads": 0}
        for k, t in zip(
            ("OLD_PRIMARY", "BUDGET_OFFLINE", "SECOND_FAILURE", "RETURN_INTERRUPTED"), (1210, 1220, 1300, 1330)
        )
    ]
    return plan, legs, faults
