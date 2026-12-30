"""从独立操作登记及网关凭据双向核对已导入的工单、步骤、计费和接收方回执。"""
from v9_evaluation import array,digest,fields,integer,require,token


def index(rows,keys):
    result={}
    for row in array(rows,100000,0):
        fields(row,keys)
        request=token(row["request"])
        require(result.setdefault(request,row)==row)
    return result


def crosscheck(data,approval,portfolio,events,charges,delivery):
    fields(approval,"portfolio operations gateway")
    fields(data,"operations gateway")
    require(approval["portfolio"]==digest(portfolio))
    for name in data:
        require(approval[name]==digest(data[name]))
    operations=index(data["operations"],"request operation task step run attempt parent purpose registered")
    gateway=index(data["gateway"],"request operation parent purpose dispatched state meter")
    expected=set(events)
    unknown=0
    mismatched=(set(operations)^expected)|(set(gateway)^expected)|(set(charges)^expected)
    linked=set()
    identities={}
    # 对所有登记先核时间，避免子请求反查父项时依赖集合迭代顺序。
    for row in gateway.values():
        integer(row["dispatched"],0,integer(portfolio["cutoff"]))
    referenced={(n["taskRef"],n["runRef"],n["stepRef"]) for n in events.values()}
    for request in expected & operations.keys() & gateway.keys() & charges.keys():
        row=operations[request]
        receipt=gateway[request]
        step=events[request]
        if receipt["state"]=="UNKNOWN":
            unknown+=1
        require(receipt["state"] in ("SUCCEEDED","FAILED","UNKNOWN","DENIED"))
        require(integer(row["registered"])<=integer(receipt["dispatched"])<=integer(portfolio["cutoff"]))
        for k in ("operation","run","step","task","purpose"):
            token(row[k])
        if (any(receipt[k]!=row[k] for k in ("operation","parent","purpose")) or
            any(row[k]!=step[k+"Ref"] for k in ("task","operation","step","run")) or
            integer(row["attempt"],1)!=step["attempt"] or receipt["meter"]!=charges[request] or
            receipt["state"]!=step["state"] or row["purpose"]!=step["kind"]):
            mismatched.add(request)
        identity=(row["task"],row["operation"],row["run"],row["step"],row["attempt"])
        require(identity not in linked)
        linked.add(identity)
        require(identities.setdefault(row["operation"],identity[:4])==identity[:4])
        parent=row["parent"]
        if parent is None and (row["task"],row["run"],step["parentRef"]) in referenced:
            mismatched.add(request)
        if parent is not None:
            root=operations.get(token(parent))
            if (root is None or parent not in gateway or
                gateway[parent]["dispatched"]>receipt["dispatched"] or root["parent"] is not None or root["task"]!=row["task"]
                or root["step"]!=step["parentRef"] or root["run"]!=row["run"]
                or integer(root["registered"])>row["registered"]):
                mismatched.add(request)
        if request in delivery and (delivery[request]!=row["operation"] or receipt["state"]!="SUCCEEDED"):
            mismatched.add(request)
    mismatched.update(delivery.keys()-expected)
    return dict(decision="HOLD" if unknown or mismatched else "REVIEW",unknown=unknown,
                differences=len(mismatched),steps=len(expected),operations=len(operations),gateway=len(gateway))
