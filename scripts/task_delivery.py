"""交付和结单由不同来源提供。仅用于有独立窗口登记的新版封包。"""
from task_steps import ref
from v9_evaluation import array, digest, fields, integer, require


def confirmed_deliveries(source,scope,orders,staff,tasks,candidates,history):
    """业务证据必须承诺完整送达回执，不能用同任务另一轮的成功推理补证。"""
    if source is None:
        return {}
    fields(source,"schema source project tenantRef app mappingRevision cutoff rows")
    require(source["schema"]=="task-delivery/1")
    authority=ref(source["source"])
    require(authority not in (scope["source"],orders,staff))
    for key in ("project","tenantRef","app","mappingRevision","cutoff"):
        require(source[key]==scope[key] and type(source[key]) is type(scope[key]))
    context={key:value for key,value in source.items() if key not in ("rows","cutoff")}
    matched={}
    unique=set()
    for row in array(source["rows"],500,0):
        fields(row,"receiptRef taskRef requestId operationRef attempt openVersion closeVersion recipientRef deliveredAt authorized")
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
                and row["openVersion"]==opened["version"] and at<end["at"]):
            continue
        node=candidates[task].get(row["requestId"])
        if not (node and row["operationRef"]==node["operationRef"] and row["attempt"]==node["attempt"]
                and opened["at"]<node["startedAt"]<=node["finishedAt"]<=at):
            continue
        require(task not in matched)
        matched[task]=dict(authority=authority,receiptRef=receipt,requestId=row["requestId"],digest=evidence)
    return matched
