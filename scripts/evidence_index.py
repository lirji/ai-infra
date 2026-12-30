"""从独立登记的原件和嵌入快照构建受限内存索引。只对授权投影计算召回和完整性。"""
from collections import defaultdict
from fractions import Fraction
import re
from evidence_search import search,original
from knowledge_review import paths
from v9_evaluation import array,digest,fields,integer,require,token


def vector(values,dimension):
    require(len(array(values,dimension))==dimension)
    norm=sum(integer(x,-32768,32767)**2 for x in values)
    require(norm>0)
    return norm


def pages(data,current):
    """按独立模型空间的整型向量做精确余弦排序，外部不得直接给定视觉名次。"""
    fields(data,"query vector index text pages")
    plan=current()
    fields(plan,"search model queryDigest entries")
    pin=digest(plan)
    config=plan["search"]
    view=config["view"]
    dimension=integer(view["dimension"],1,4096)
    model=token(plan["model"])
    require(config["visualEnabled"] is True and data["query"]==config["query"])
    query=data["vector"]
    vector(query,dimension)
    require(digest([view,model,data["query"],query])==plan["queryDigest"])
    visible=config["visible"]
    entries=plan["entries"]
    require(type(entries) is dict and entries.keys()==visible.keys() and len(entries)<=10000)
    keys=set()
    scores={}
    for item in array(data["index"],10000,0):
        ref=token(item["ref"])
        if ref not in visible:
            continue
        fields(item,"ref meta vector regionsDigest")
        require(ref not in scores and digest([view,model,item])==entries[ref])
        meta=item["meta"]
        fields(meta,"doc version page image crop rotation")
        key=(token(meta["doc"]),token(meta["version"]),integer(meta["page"],1))
        require(key not in keys and visible[ref]==digest(dict(view=view,**meta)))
        keys.add(key)
        require(all(re.fullmatch("[0-9a-f]{64}",token(v)) for v in (meta["image"],item["regionsDigest"])))
        original([0,0,1,1],meta["crop"],meta["rotation"])
        norm=vector(item["vector"],dimension)
        dot=sum(a*b for a,b in zip(query,item["vector"]))
        # 查询范数是正常数。保留符号的平方严格保持正负余弦的顺序。
        scores[ref]=Fraction(dot*abs(dot),norm)
        if ref in data["pages"]:
            require(digest(data["pages"][ref]["regions"])==item["regionsDigest"])
    require(scores.keys()==visible.keys())
    ranking=sorted(scores,key=lambda ref:(-scores[ref],ref))[:5]
    def active():
        if digest(current())!=pin:
            raise PermissionError()
        return config
    result=search(dict(view=view,query=data["query"],text=data["text"],visual=ranking,pages=data["pages"]),active)
    return dict(result,indexDigest=digest(entries),visual=ranking)


def relations(data,current,now):
    """按来源校验完整的可见边，再以方向建立邻接表。任一原件撤回即丢弃整次结果。"""
    fields(data,"view seeds types at edges")
    plan=current()
    fields(plan,"view types visible sources")
    view=plan["view"]
    fields(view,"tenant partition generation authRevision")
    for k in ("generation","authRevision"):
        integer(view[k],1)
    for k in ("tenant","partition"):
        token(view[k])
    require(digest(view)==digest(data["view"]))
    at=integer(data["at"],0,now)
    types={token(x) for x in array(data["types"],10)}
    require(types<=set(array(plan["types"],10)))
    pin=digest(plan)
    def active():
        if digest(current())!=pin:
            raise PermissionError()
        return view
    fields(plan["visible"],"node edge source")
    permitted={k:set(array(v,30000,0)) for k,v in plan["visible"].items()}
    def allowed(kind,obj):
        return digest(obj) in permitted[kind]
    by_source=defaultdict(list)
    adj=defaultdict(dict)
    unique=set()
    for edge in array(data["edges"],10000,0):
        stamp=digest(edge)
        if not allowed("edge",stamp):
            continue
        fields(edge,"tenant partition generation fromRef toRef type validFrom validTo sourceVersion spanRef reviewState")
        require(all(edge[k]==view[k] for k in ("tenant","partition","generation")))
        a,b=token(edge["fromRef"]),token(edge["toRef"])
        source=token(edge["sourceVersion"]),token(edge["spanRef"])
        if not (allowed("source",source) and allowed("node",a) and allowed("node",b)):
            continue
        if edge["reviewState"]!="APPROVED" or token(edge["type"]) not in types:
            continue
        if not integer(edge["validFrom"])<=at<integer(edge["validTo"]):
            continue
        identity=(a,b,edge["type"],source)
        require(identity not in unique)
        unique.add(identity)
        by_source[digest(source)].append(stamp)
        adj[a][stamp]=edge
    # 来源清单只含所选时点、方向和权限下的非空原件，不泄露不可见节点数。
    require({ref:digest(sorted(ids)) for ref,ids in by_source.items()}==plan["sources"])
    def adjacent(node,limit):
        return [adj[node][k] for k in sorted(adj[node])[:limit]]
    result=paths(view,data["seeds"],data["types"],at,adjacent,allowed,active)
    return dict(result,decision="HOLD" if result["partial"] else "REVIEW",asOf=at,view=view)
