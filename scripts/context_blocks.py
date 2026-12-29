"""依赖闭包装配与整包复测。模型请求内容只在调用方内存中存在。"""
from hashlib import sha256

from inference_review import context
from v9_evaluation import array,canonical,digest,fields,integer,require,token


def assemble(data,current,measure,now):
    """由部署侧提供只读分词器，接收最终序列化字节。授权或来源版本变化即丢弃选择。"""
    fields(data,"scope revision blocks tools options")
    grant=current()
    frozen=digest(grant)
    fields(grant,"scope revision sources model tokenizer expires modelLimit outputReserve hardBytes remainingNano remainingMs reuseSamples expectedUses")
    require(token(data["scope"])==grant["scope"] and integer(data["revision"],1)==integer(grant["revision"],1))
    require(integer(grant["expires"])>integer(now))
    tokenizer=token(grant["tokenizer"])
    blocks={}
    required=set()
    pairs=[]
    pending=None
    for block in array(data["blocks"],4096):
        fields(block,"id sourceRevision kind required dependsOn message")
        key=token(block["id"])
        kind=block["kind"]
        require(key not in blocks and type(block["required"]) is bool)
        require(kind in ("SYSTEM","QUESTION","TOOL_CALL","TOOL_RESULT","FACT","NEGATION","EVIDENCE",
                         "HISTORY","SUMMARY","RECALL"))
        for dep in array(block["dependsOn"],64,0):
            require(token(dep) in blocks)
        if kind=="TOOL_RESULT":
            require(pending is not None and block["message"]["tool_call_id"]==pending[1])
            pairs.append([pending[0],key])
            pending=None
        else:
            require(pending is None)
        if kind=="TOOL_CALL":
            call,=array(block["message"]["tool_calls"],1)
            pending=key,token(call["id"])
        role=block["message"]["role"]
        expected={"SYSTEM":"system","QUESTION":"user","TOOL_CALL":"assistant","TOOL_RESULT":"tool"}
        require(role in ("user","assistant") if kind not in expected else role==expected[kind])
        require(("tool_calls" in block["message"])==(kind=="TOOL_CALL"))
        require(("tool_call_id" in block["message"])==(kind=="TOOL_RESULT"))
        if block["required"] or kind in ("SYSTEM","QUESTION","FACT","NEGATION","EVIDENCE"):
            required.add(key)
        require(token(block["sourceRevision"]) and grant["sources"][key]==digest(block))
        blocks[key]=block
    kinds=[b["kind"] for b in blocks.values()]
    require(pending is None and kinds[0]=="SYSTEM" and kinds[-1]=="QUESTION"
            and kinds.count("QUESTION")==kinds.count("SYSTEM")==1)
    require(set(blocks)==set(grant["sources"]))
    array(data["tools"],64,0)
    partners={k:pair for pair in pairs for k in pair}
    candidates=[]
    payloads={}
    for option in array(data["options"],4):
        fields(option,"strategy include setupNano firstNano reuseNano extraMs qualityApproved")
        strategy=option["strategy"]
        require(strategy in ("FULL","WINDOW","SUMMARY","RECALL") and strategy not in payloads)
        refs=set()
        todo=list(required)+array(option["include"],4096,0)
        if strategy=="FULL":
            todo.extend(k for k,b in blocks.items() if b["kind"] not in ("SUMMARY","RECALL"))
        while todo:
            key=token(todo.pop())
            if key in refs:
                continue
            refs.add(key)
            todo.extend(blocks[key]["dependsOn"])
            todo.extend(partners.get(key,[]))
        selected=[k for k in blocks if k in refs]
        extras={blocks[k]["kind"] for k in refs}&{"SUMMARY","RECALL"}
        require(extras==({strategy} if strategy in ("SUMMARY","RECALL") else set()))
        body=canonical(dict(model=token(grant["model"]),tools=data["tools"],max_tokens=grant["outputReserve"],
                            messages=[blocks[k]["message"] for k in selected])).encode()
        payloads[strategy]=body
        metadata={k:v for k,v in option.items() if k!="include"}
        candidates.append(dict(metadata,scope=grant["scope"],expires=grant["expires"],refs=selected,
                               bytes=len(body),tokens=integer(measure(tokenizer,body),1)))
    uses=integer(grant["expectedUses"],1,10000) if integer(grant["reuseSamples"])>=30 else 1
    result=context(dict(schema="context-plan/1",scope=grant["scope"],now=now,remainingMs=grant["remainingMs"],
                        remainingNano=grant["remainingNano"],modelLimit=grant["modelLimit"],
                        outputReserve=grant["outputReserve"],hardBytes=grant["hardBytes"],expectedUses=uses,
                        required=sorted(required),pairs=pairs,candidates=candidates))
    if digest(current())!=frozen:
        raise PermissionError()
    result.update(expectedUses=uses,revision=data["revision"],inputDigest=digest(data))
    if result["decision"]=="HOLD":
        return result,None
    chosen=payloads[result["strategy"]]
    result.update(requestDigest=sha256(chosen).hexdigest(),requestBytes=len(chosen))
    return result,chosen
