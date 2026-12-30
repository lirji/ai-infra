"""交付和结单由不同来源提供。仅用于有独立窗口登记的新版封包。"""
from task_steps import ref
from v9_evaluation import array, digest, fields, integer, require


def ordered_delivery(order, opened, closed, node, forbidden):
    """顺序依据必须覆盖这次开单、具体推理的首尾原件、送达和结单，不能拼接多个来源的本地序号。"""
    if order is None:
        return False
    fields(order,"authority evidenceRef openEventId closeEventId startDigest finishDigest positions")
    authority=ref(order["authority"])
    ref(order["evidenceRef"])
    sequence=array(order["positions"],5,5)
    positions=[integer(n,1) for n in sequence]
    return (authority not in forbidden and all(a<b for a,b in zip(positions,positions[1:]))
            and order["openEventId"]==opened["id"] and order["closeEventId"]==closed["id"]
            and order["startDigest"]==node["firstDigest"] and order["finishDigest"]==node["lastDigest"])


def confirmed_deliveries(source,scope,orders,staff,tasks,candidates,history):
    """业务证据必须承诺完整送达回执，不能用同任务另一轮的成功推理补证。"""
    if source is None:
        return {}
    fields(source,"schema source project tenantRef app mappingRevision cutoff rows")
    ordered=source["schema"]=="task-delivery/2"
    require(ordered or source["schema"]=="task-delivery/1")
    authority=ref(source["source"])
    require(authority not in (scope["source"],orders,staff))
    for key in ("project","tenantRef","app","mappingRevision","cutoff"):
        require(source[key]==scope[key] and type(source[key]) is type(scope[key]))
    context={key:value for key,value in source.items() if key not in ("rows","cutoff")}
    matched={}
    unique=set()
    evidence_refs=set()
    for row in array(source["rows"],500,0):
        fields(row,"receiptRef taskRef requestId operationRef attempt openVersion closeVersion recipientRef deliveredAt authorized"+(" order" if ordered else ""))
        receipt=ref(row["receiptRef"])
        require(receipt not in unique)
        unique.add(receipt)
        task=ref(row["taskRef"])
        require(task in tasks and type(row["authorized"]) is bool)
        for key in ("recipientRef","operationRef","requestId"):
            ref(row[key])
        for key in ("attempt","openVersion","closeVersion"):
            integer(row[key],1)
        at=integer(row["deliveredAt"],0,scope["cutoff"])
        end=history[task][-1] if history[task] else None
        opened=next((r for r in reversed(history[task]) if r["status"] in ("OPEN","REOPENED")),None)
        evidence=digest(dict(context=context,receipt=row))
        if not (row["authorized"] and opened and end and end["status"]=="SOLVED"
                and end["evidence"]==evidence and row["closeVersion"]==end["version"]
                and row["openVersion"]==opened["version"] and at<=end["at"]):
            continue
        node=candidates[task].get(row["requestId"])
        if not (node and row["operationRef"]==node["operationRef"] and row["attempt"]==node["attempt"]
                and opened["at"]<=node["startedAt"]<=node["finishedAt"]<=at):
            continue
        if ordered:
            order=row["order"]
            if not ordered_delivery(order,opened,end,node,{scope["source"],orders,staff,authority}):
                continue
            identity=order["authority"],order["evidenceRef"]
            require(identity not in evidence_refs)
            evidence_refs.add(identity)
        elif opened["at"]==node["startedAt"] or at==end["at"]:
            # 第一版回执没有跨来源因果序号，保持原来的严格时间边界。
            continue
        require(task not in matched)
        matched[task]=dict(authority=authority,receiptRef=receipt,requestId=row["requestId"],digest=evidence)
    return matched
