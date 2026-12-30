"""受控切换和回迁必须分别通过原十三类核对，并验证首写收据和反向连续位点。"""
from v9_evaluation import array,digest,fields,integer,require,token
from v9_offsite_check import verify


def roundtrip(data,plan):
    fields(plan,"epoch maxWriteMs maxCapacityMs outbound inbound")
    fields(data,"planDigest legs faults")
    require(data["planDigest"]==digest(plan))
    epoch=integer(plan["epoch"],1)
    first,second=plan["outbound"],plan["inbound"]
    require(first["partition"]==second["partition"] and first["runId"]!=second["runId"])
    require(first["sourceDomain"]==second["targetDomain"] and first["targetDomain"]==second["sourceDomain"])
    require(first["recovery"]["source"]==second["recovery"]["destination"]
            and first["recovery"]["destination"]==second["recovery"]["source"])
    require(set(first["recovery"]["deleted"])<=set(second["recovery"]["deleted"]))
    previous=len(first["commits"])
    require(len(second["commits"])>previous and digest(second["commits"][:previous])==digest(first["commits"]))
    seen=set()
    def receipt(ref):
        require(token(ref) not in seen)
        seen.add(ref)
    reports=[]
    ok=True
    legs=array(data["legs"],2,2)
    for index,(spec,leg) in enumerate(zip((first,second),legs)):
        fields(leg,"proof epoch fencedAt fences pending firstWriteAt writeReceipt writes approval accountDeltaNano")
        proof=leg["proof"]
        report=verify(spec,proof)
        row=proof["observation"]
        require(integer(leg["epoch"])==epoch+index+1)
        require(row["failureAt"]<=integer(leg["fencedAt"])<=row["firstValidAt"]<=integer(leg["firstWriteAt"])<=row["fullCapacityAt"])
        for probe in proof["probes"].values():
            receipt(probe["receipt"])
            require(probe["at"]>=leg["fencedAt"])
        receipt(leg["approval"])
        receipt(leg["writeReceipt"])
        fields(leg["fences"],"gateway jobs workflow billing budget domain")
        for check in leg["fences"].values():
            fields(check,"receipt epoch writes")
            receipt(check["receipt"])
            require(integer(check["epoch"])==leg["epoch"]-1 and integer(check["writes"])==0)
        require(integer(leg["accountDeltaNano"])==integer(leg["pending"])==0 and integer(leg["writes"])==1)
        write=leg["firstWriteAt"]-row["failureAt"]
        ok &= (report["passed"] and report["missing"]==0 and write<=integer(plan["maxWriteMs"])
               and report["fullCapacityMs"]<=integer(plan["maxCapacityMs"]))
        reports.append(dict(report,writeMs=write,ageMs=row["failureAt"]-row["recoveredAt"]))
    require(second["commits"][previous]["committedAt"]==legs[0]["firstWriteAt"])
    start=legs[0]["proof"]["observation"]["fullCapacityAt"]
    failure=legs[1]["proof"]["observation"]["failureAt"]
    require(start<failure)
    for reason,fault in zip(("OLD_PRIMARY","BUDGET_OFFLINE","SECOND_FAILURE","RETURN_INTERRUPTED"),
                            array(data["faults"],4,4)):
        fields(fault,"reason at receipt newWrites repeatedCharges sourceReads")
        require(fault["reason"]==reason)
        start=integer(fault["at"],max(start+1,failure if reason=="SECOND_FAILURE" else 0),legs[1]["fencedAt"])
        receipt(fault["receipt"])
        require(integer(fault["newWrites"])==integer(fault["repeatedCharges"])==integer(fault["sourceReads"])==0)
    return dict(decision="REVIEW" if ok else "HOLD",legs=reports,cutoverAllowed=False)
