"""按已审批的测试店规则生成封闭事实段。只有受限交付方能接收正文和引用。"""
from copy import deepcopy
from datetime import timedelta
from refund_policy import evaluate,local_day
from v9_evaluation import array,digest,fields,integer,require,token


def statements(order,rule,result,book):
    """支付日为第 1 日。只处理明确核准的剩余实付口径，不推断税费、运费或折扣。"""
    require(result["policyVersion"]==rule["version"] and rule["status"]=="ACTIVE")
    require(rule["start"]<=order["paid"]<rule["end"])
    require(all(order[k]==rule[k] for k in ("policy","view","scope","conditionDigest")))
    refs=result["citations"]
    def line(kind,value,keys):
        citations=[]
        for key in keys:
            group=refs[key]
            require(group in result["evidenceGroups"])
            citations.append(dict(fact=key,group=group,proof=rule["groups"][group]))
        return dict(kind=kind,value=value,citations=citations)
    if order["intent"]=="CHANNEL":
        require(book is None and result["answer"]=="ORIGINAL")
        return [line("CHANNEL","ORIGINAL",["channel"])]
    keys=["category","deadline","opened_exception"]
    limit=local_day(order["paid"])+timedelta(days=integer(rule["days"],1)-1)
    answer="EXCLUDED" if order["custom"] else ("ELIGIBLE" if local_day(order["requested"])<=limit else "EXPIRED")
    require(result["answer"]==answer)
    lines=[line("ELIGIBILITY",answer,keys)]
    if not order["custom"]:
        lines.append(line("LAST_DAY",limit.isoformat(),keys))
    if book is not None:
        require(answer=="ELIGIBLE" and rule["amountBasis"]=="NET_REMAINING")
        fields(book,"orderRef currency paidMinor refundedMinor receiptRef")
        require(token(order["orderRef"])==book["orderRef"])
        require(token(book["currency"])==rule["currency"] and len(book["currency"])==3
                and book["currency"].isascii() and book["currency"].isalpha() and book["currency"].isupper())
        paid=integer(book["paidMinor"])
        value=paid-integer(book["refundedMinor"],0,paid)
        part=line("REMAINING",dict(minor=value,currency=book["currency"]),keys)
        proof=rule["amountProof"]
        fields(proof,"group facts span sourceDigest")
        require(proof["facts"]==dict(amountBasis="NET_REMAINING",currency=book["currency"]))
        token(proof["span"])
        require(len(token(proof["sourceDigest"]))==64 and
                all(c in "0123456789abcdef" for c in proof["sourceDigest"]))
        group=token(proof["group"])
        require(rule["groups"][group]==digest(proof))
        part["citations"].append(dict(fact="amountBasis",group=group,proof=digest(proof)))
        part["receiptRef"]=token(book["receiptRef"])
        lines.append(part)
    return lines


def deliver(data,approval,current,send,remaining_ms):
    """先验证全部主张，再逐段复核。发送端须原子校验授权代际、按段幂等并回传相同收据。"""
    acknowledged=0
    def stop(status):
        return dict(decision="HOLD",status=status,lastConfirmed=acknowledged)
    try:
        fields(data,"order registry rounds book claims")
        order,registry,book=deepcopy((data["order"],data["registry"],data["book"]))
        approval=deepcopy(approval)
        fields(approval,"view epoch deliveryRef orderDigest registryDigest bookDigest author reviewer")
        require(token(approval["author"])!=token(approval["reviewer"]))
        require(token(approval["view"])==order["view"] and integer(approval["epoch"],1))
        token(approval["deliveryRef"])
        require([digest(v) for v in (order,registry,book)]==
                [approval[k] for k in ("orderDigest","registryDigest","bookDigest")])
        def view():
            return approval["view"] if digest(current())==digest(approval) else None
        if not view():
            return stop("DENY")
        rounds=iter(array(data["rounds"],2,0))
        result=evaluate(order,array(registry,1000),lambda *_:next(rounds,[]),view,remaining_ms)
        if result["action"]!="ANSWER":
            return stop(result["action"])
        rule,=[r for r in registry if r["version"]==result["policyVersion"] and r["status"]=="ACTIVE"
               and all(r[k]==order[k] for k in ("policy","scope","view","conditionDigest"))]
        parts=statements(order,rule,result,book)
        # 只接受完整、同序且逐字段相同的结构化主张，拒绝附加自由文本和布尔值冒充金额。
        require(digest(parts)==digest(data["claims"]))
        for i,part in enumerate(parts,1):
            envelope=dict(deliveryRef=approval["deliveryRef"],sequence=i,total=len(parts),
                          authorization=digest(approval),policyVersion=rule["version"],claim=part)
            receipt=digest(envelope)
            if remaining_ms()<=0 or not view():
                return stop("STOPPED")
            try:
                ack=send(envelope)
            except PermissionError:
                return stop("STOPPED")
            except (OSError,TimeoutError):
                return stop("UNKNOWN")
            if ack!=receipt:
                return stop("UNKNOWN")
            acknowledged=i
        return dict(decision="REVIEW",status="CONFIRMED",lastConfirmed=acknowledged)
    except (ValueError,KeyError,TypeError,AttributeError,ArithmeticError,OSError,RecursionError):
        return stop("UNAVAILABLE")
