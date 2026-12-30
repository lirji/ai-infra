"""受限引用复核。调用方提供当前授权读取函数，本文不保存正文或代替身份服务。"""
from collections import deque
from itertools import islice

from evidence_pilot import overlap
from v9_evaluation import array, digest, fields, integer, require, token


def memory(snapshot, current, now):
    """按事实版本和墓碑筛选，任何一项依赖失效都不重用派生摘要。"""
    fields(snapshot, "scope authRevision through facts derived")
    grant = current()
    if not grant or grant["allowed"] is not True:
        raise PermissionError()
    frozen = digest(grant)
    scope = snapshot["scope"]
    fields(scope,"tenant app subject purpose session")
    for value in scope.values():
        token(value)
    if (grant["scope"]!=scope or integer(grant["expires"])<=integer(now)
            or integer(grant["authRevision"],1)!=integer(snapshot["authRevision"],1)
            or integer(snapshot["through"])!=integer(grant["through"])):
        raise PermissionError()
    items = {}
    for fact in array(snapshot["facts"],5000,0):
        fields(fact,"scope key revision sourceRef ref state confirmed expires")
        if fact["scope"]!=scope:
            continue
        key = token(fact["key"])
        version = integer(fact["revision"],1)
        if version!=integer(grant["latest"].get(key,0)) or version<=integer(grant["tombstones"].get(key,0)):
            continue
        require(key not in items)
        if fact["confirmed"] is True and fact["state"]=="ACTIVE" and now<integer(fact["expires"]):
            token(fact["sourceRef"])
            token(fact["ref"])
            items[key] = fact
    selected = dict(list(items.items())[:3])
    derived = []
    for row in array(snapshot["derived"],500,0):
        fields(row,"scope dependencies ref expires authRevision")
        if row["scope"]!=scope or integer(row["authRevision"])!=grant["authRevision"] or integer(row["expires"])<=now:
            continue
        deps = row["dependencies"]
        if type(deps) is dict and deps and all(k in selected and integer(v,1)==selected[k]["revision"] for k,v in deps.items()):
            derived.append(token(row["ref"]))
    if digest(current())!=frozen:
        raise PermissionError()
    return dict(facts=[f["ref"] for f in selected.values()],summaries=derived)


def paths(view, seeds, types, at, adjacent, allowed, current):
    """广度优先搜索最近合法路径。邻接读取须限制在已授权投影；返回前再次验证整条路径。"""
    fields(view,"tenant partition generation authRevision")
    stamp=digest(view)
    integer(at)
    def check():
        if digest(current())!=stamp:
            raise PermissionError()
    check()
    seeds = list(dict.fromkeys(token(s) for s in array(seeds,10)))
    permitted = {token(t) for t in array(types,10)}
    if not all(allowed("node",s) is True for s in seeds):
        raise PermissionError()
    work = deque((s,[]) for s in seeds)
    distance = dict.fromkeys(seeds,0)
    expanded = {}
    seen_paths = set()
    output = []
    total = 0
    partial = False
    while work:
        key, prefix = work.popleft()
        if len(prefix)>=2:
            continue
        check()
        if allowed("node",key) is not True:
            raise PermissionError()
        # 同一中间节点只读一次。多条等长前缀共用已核边，不重复占用扫描额度。
        if key not in expanded:
            edges=list(islice(adjacent(key,11),11))
            take=min(len(edges),10,50-total)
            partial |= len(edges)>take
            expanded[key]=edges[:take]
            total+=take
        for edge in expanded[key]:
            fields(edge,"tenant partition generation fromRef toRef type validFrom validTo sourceVersion spanRef reviewState")
            if not all(edge[k]==view[k] for k in ("tenant","partition","generation")) or edge["fromRef"]!=key:
                raise PermissionError()
            target = token(edge["toRef"])
            if edge["type"] not in permitted or edge["reviewState"]!="APPROVED" or distance.get(target,3)<len(prefix)+1:
                continue
            if not integer(edge["validFrom"])<=at<integer(edge["validTo"]):
                continue
            evidence = token(edge["sourceVersion"]),token(edge["spanRef"])
            if (allowed("edge",digest(edge)) is not True or allowed("node",target) is not True
                    or allowed("source",evidence) is not True):
                continue
            path=prefix+[dict(edge)]
            identity=digest(path)
            if identity in seen_paths:
                continue
            seen_paths.add(identity)
            output.append(path)
            distance[target]=len(path)
            work.append((target,path))
    for path in output:
        for e in path:
            if not all(allowed(kind,obj) is True for kind,obj in (
                    ("node",e["fromRef"]),("node",e["toRef"]),("edge",digest(e)),
                    ("source",(e["sourceVersion"],e["spanRef"])))):
                raise PermissionError()
    check()
    return dict(paths=output,partial=partial,complete=not partial,depth=2,examined=total)


def visual_trial(cases):
    """用业务复核的页、区域和关键字段对照三组结果，不把错误版本当作命中。"""
    names=("ocr","visual","region")
    totals={k:dict(hits=0,correct=0,iou=0.0,nano=0) for k in names}
    unique=set()
    regressions=0
    for case in array(cases,10000):
        fields(case,"id reviewers page box critical ocr visual region")
        require(token(case["id"]) not in unique)
        unique.add(case["id"])
        require(len({token(x) for x in array(case["reviewers"],10,2)})>=2)
        require(type(case["critical"]) is bool)
        gold = token(case["page"])
        overlap(case["box"],case["box"])
        passed={}
        for name in names:
            row = case[name]
            fields(row,"pages cited box correct nano")
            ranked = [token(p) for p in array(row["pages"],5,0)]
            require(len(set(ranked))==len(ranked))
            require(row["cited"] is None or row["cited"] in ranked)
            item=totals[name]
            item["hits"]+=int(gold in ranked)
            item["nano"]+=integer(row["nano"])
            area=overlap(case["box"],row["box"]) if gold==row["cited"] and row["box"] is not None else 0
            item["iou"]+=area
            passed[name]=row["correct"] is True and gold==row["cited"] and (name!="region" or area>=.5)
            item["correct"]+=int(passed[name])
        regressions+=int(case["critical"] and passed["ocr"] and not passed["region"])
    n=len(unique)
    for item in totals.values():
        item.update(recall5=item["hits"]/n,meanIou=item["iou"]/n)
    base, final = totals["ocr"], totals["region"]
    gain=final["correct"]-base["correct"]
    ok=n>=30 and not regressions and gain>0 and (final["hits"]-base["hits"])*20>=n
    return dict(decision="REVIEW" if ok else "HOLD",arms=totals,regressions=regressions,
                extraNanoPerGain=(final["nano"]-base["nano"])/gain if gain>0 else None)
