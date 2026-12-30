"""离线验证步骤来源。只接受独立登记清单固定的完整导出，不从步骤创建工单。"""
import re
from business_gate import UUID
from v9_evaluation import MAX_BYTES, canonical, digest, fields, integer, require
from v9_readiness import digest as raw_digest, parse, read

SCOPE = "source project tenantRef app mappingRevision"
EVENT = SCOPE + " schema eventId streamRef sequence taskRef runRef stepRef parentRef operationRef attempt kind state occurredAt refs"
REFS = {
    "PLAN": "planRevision",
    "HUMAN": "outcomeEventId",
    "RETRIEVAL": "viewRef policyVersion authRevision evidenceSetRef",
    "INFERENCE": "requestId promptRevision policyVersion authRevision delivery",
    "TOOL": "toolVersion toolOperationRef",
    "SUMMARY": "requestId",
    "CHECK": "checkRef",
}
TERMINAL = {"SUCCEEDED", "FAILED", "DENIED"}
DELIVERY = {"DELIVERED", "PARTIAL", "NOT_DELIVERED", "UNKNOWN"}


def ref(v):
    require(type(v) is str and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", v))
    return v


def check_event(e, scope):
    fields(e, EVENT)
    require(e["schema"] == "task-step/1" and e["kind"] in REFS)
    for k in SCOPE.split():
        require(e[k] == scope[k])
    integer(e["project"], 1)
    for k in ("eventId", "streamRef", "runRef", "taskRef", "stepRef", "operationRef"):
        ref(e[k])
    if e["parentRef"] is not None:
        ref(e["parentRef"])
    integer(e["sequence"], 1)
    integer(e["attempt"], 1)
    integer(e["occurredAt"], 0, scope["cutoff"])
    r = e["refs"]
    keys = set(REFS[e["kind"]].split())
    require(type(r) is dict and set(r) <= keys)
    require(e["kind"] == "INFERENCE" or keys == set(r))
    for k, v in r.items():
        if k.endswith("Revision"):
            integer(v, 1)
        elif k == "requestId":
            require(UUID.fullmatch(ref(v)))
        elif k == "delivery":
            require(v in DELIVERY)
            if v == "DELIVERED":
                require(e["state"] == "SUCCEEDED" and "requestId" in r)
        else:
            ref(v)


def checked_page(folder,scope,i,previous):
    """核对单页原件。调用方负责前置位点、跨页批号和最终封口。"""
    p=folder/str(i)
    require(folder.is_dir() and not folder.is_symlink() and p.is_dir() and not p.is_symlink())
    require({x.name for x in p.iterdir()}=={"manifest.json","events.jsonl"})
    raw=read(p/"manifest.json",65536)
    m=parse(raw)
    fields(m,SCOPE+" schema batchId pageNo previousDigest fromExclusive throughInclusive cutoff exportedAt rows eventsDigest")
    require(m["schema"]=="task-steps/1" and integer(m["pageNo"])==i)
    for k in SCOPE.split():
        require(m[k]==scope[k] and type(m[k]) is type(scope[k]))
    require(integer(m["cutoff"])==integer(scope["cutoff"])<=integer(m["exportedAt"]))
    ref(m["batchId"])
    require(m["previousDigest"]==previous)
    n=integer(m["rows"],0,500)
    start=integer(m["fromExclusive"])
    end=integer(m["throughInclusive"])
    require(end>start if n else end==start)
    buf=read(p/"events.jsonl",8*1024**2-len(raw))
    require(raw_digest(buf)==m["eventsDigest"])
    require(b"\r" not in buf and buf.count(b"\n")==n and (not buf or buf.endswith(b"\n")))
    rows=[]
    for line in buf.split(b"\n")[:-1]:
        e=parse(line)
        check_event(e,scope)
        rows.append(e)
    return m,raw_digest(raw),len(buf)+len(raw),rows


def validate_packs(packs, pins, total):
    """每个归档包承诺精确页区间、行数、字节和前包摘要。禁止按引用拼接本地路径。"""
    require(type(packs) is list and 1 <= len(packs) <= 4)
    prior, first, rows, seen = None, 1, 0, set()
    for pack in packs:
        fields(pack, "archiveRef firstPage lastPage bytes rows previousDigest digest")
        archive = ref(pack["archiveRef"])
        require(archive not in seen and pack["previousDigest"] == prior)
        seen.add(archive)
        require(integer(pack["firstPage"], 1) == first)
        last = integer(pack["lastPage"], first, len(pins))
        integer(pack["bytes"], 1, MAX_BYTES)
        rows += integer(pack["rows"], 0, (last-first+1)*500)
        body = {k:v for k,v in pack.items() if k != "digest"}
        prior = digest(dict(body, pageDigests=pins[first-1:last]))
        require(pack["digest"] == prior)
        first = last + 1
    require(first == len(pins)+1 and rows == total)


def locate_pack(folder, packs, page):
    """目录从受限序号产生，页号和前页摘要跨包连续。"""
    if packs is None:
        return folder, None
    require(folder.is_dir() and not folder.is_symlink())
    for number, pack in enumerate(packs, 1):
        if pack["firstPage"] <= page <= pack["lastPage"]:
            return folder / f"pack-{number}", pack
    raise ValueError("归档缺页")


def verified_pages(folder, scope, pins=None, packs=None):
    """仅在生成器耗尽后使用结果，尾页独立承诺失败时整份丢弃。"""
    fields(scope, SCOPE + " pages through count sha256 cutoff")
    integer(scope["project"], 1, 2147483647)
    for k in ("source", "tenantRef", "app", "mappingRevision"):
        ref(scope[k])
    previous = None
    seen = set()
    through = size = count = pack_rows = 0
    for i in range(1, integer(scope["pages"], 1, 1000) + 1):
        root, pack = locate_pack(folder,packs,i)
        m,previous,length,rows=checked_page(root,scope,i,previous)
        require(pins is None or pins[i-1]==previous)
        require(m["batchId"] not in seen and m["fromExclusive"]==through)
        seen.add(m["batchId"])
        through=m["throughInclusive"]
        count+=len(rows)
        size+=length
        pack_rows+=len(rows)
        require(size<=MAX_BYTES)
        if pack and i==pack["lastPage"]:
            require(size==pack["bytes"] and pack_rows==pack["rows"])
            size=pack_rows=0
        yield rows
    require(previous == scope["sha256"] and through == integer(scope["through"]) and count == integer(scope["count"]))


def pages(folder, scope, pins=None, packs=None):
    """保留原逐事件复算接口。"""
    for rows in verified_pages(folder,scope,pins,packs):
        yield from rows


def projection_digests(folder, scope, pins, packs, tasks, receipts=None):
    """供独立导出端从原件固定第四版摘要。接收端只能核验已登记值。"""
    validate_packs(packs,pins,scope["count"])
    state=StepProjection(tasks,receipts)
    result=[]
    for number,rows in enumerate(verified_pages(folder,scope,pins,packs),1):
        delta=state.page(rows,number,pins[number-1])
        require(len(canonical(delta).encode())<=8*1024**2)
        result.append(digest(delta))
    state.finish()
    return result


class StepProjection:
    """在分页边界保留步骤树、重试、流序和待核查单。归档复算与增量接收使用相同状态转换。"""

    def __init__(self, tasks, receipts=None):
        self.tasks = tasks
        self.streams, self.nodes, self.latest, self.ids, self.operations = {}, {}, {}, set(), {}
        confirmations = {}
        for receipt in receipts or []:
            fields(receipt, "source taskRef runRef stepRef attempt operationRef unknownEventId finalEventId state evidenceRef")
            ref(receipt["source"])
            ref(receipt["evidenceRef"])
            integer(receipt["attempt"], 1)
            key = ref(receipt["finalEventId"])
            require(key not in confirmations and receipt["state"] in ("SUCCEEDED","FAILED"))
            confirmations[key] = receipt
        self.confirmations = confirmations

    def apply(self, events):
        """一页全部通过后才能保存。失败时调用方丢弃当前实例。"""
        streams, nodes, latest = self.streams, self.nodes, self.latest
        ids, operations, confirmations, tasks = self.ids, self.operations, self.confirmations, self.tasks
        changed = {}
        consumed = []
        for e in events:
            task, run, step, attempt = (e[k] for k in ("taskRef", "runRef", "stepRef", "attempt"))
            require(task in tasks and tasks[task] <= e["occurredAt"])
            require(e["eventId"] not in ids)
            ids.add(e["eventId"])
            stream = e["streamRef"]
            require(streams.get(stream, (task, run, 0)) == (task, run, e["sequence"] - 1))
            streams[stream] = (task, run, e["sequence"])
            key = task, run, step
            parent = e["parentRef"]
            state = e["state"]
            if state == "STARTED":
                require(attempt == latest.get(key, 0) + 1)
                if attempt > 1:
                    prev = nodes[key, attempt - 1]
                    require(prev["state"] == "FAILED" and prev["kind"] == e["kind"] and prev["parentRef"] == parent)
                    require(prev["finishedAt"] <= e["occurredAt"])
                depth = 0
                if parent is not None:
                    pk = task, run, parent
                    require(pk in latest and pk != key)
                    ancestor = nodes[pk, latest[pk]]
                    require(ancestor["state"] == "STARTED" and ancestor["startedAt"] <= e["occurredAt"])
                    depth = ancestor["depth"] + 1
                    require(depth < 32)
                require(operations.setdefault(e["operationRef"], key) == key)
                latest[key] = attempt
                nodes[key, attempt] = dict(e, refs=dict(e["refs"]), startedAt=e["occurredAt"], depth=depth, firstDigest=digest(e))
            else:
                require(state in TERMINAL | {"UNKNOWN"} and latest.get(key) == attempt)
                node = nodes[key, attempt]
                if node["state"] == "UNKNOWN":
                    # 只核销由独立领域来源固定的同一次操作。新尝试或换操作号不能绕过待查状态。
                    consumed.append(e["eventId"])
                    proof = confirmations.pop(e["eventId"], None)
                    require(proof and proof["source"] != e["source"] and proof["unknownEventId"] == node["unknownEventId"])
                    require(all(proof[k] == e[k] for k in ("taskRef","runRef","stepRef","attempt","operationRef","state")))
                    require(node["finishedAt"] <= e["occurredAt"])
                else:
                    require(node["state"] == "STARTED" and node["startedAt"] <= e["occurredAt"])
                if state == "UNKNOWN":
                    node["unknownEventId"] = e["eventId"]
                for k in ("parentRef", "operationRef", "streamRef", "kind"):
                    require(node[k] == e[k])
                for k, v in node["refs"].items():
                    if k != "delivery":
                        require(e["refs"].get(k, v) == v)
                node["refs"].update(e["refs"])
                node.update(state=state, finishedAt=e["occurredAt"], lastDigest=digest(e))
            changed[key,attempt] = nodes[key,attempt]
        return list(changed.values()), consumed

    def page(self, rows, number, pin):
        """从已校验的原件生成变更。跨页更新不改变步骤首次出现的次序。"""
        changes, consumed = self.apply(rows)
        return dict(page=number, pageDigest=pin, events=event_stamps(rows), consumed=consumed,
                    changes=[dict(node,refs=dict(node["refs"])) for node in changes])

    def restore(self, delta, number, pin, expected):
        """只合并与独立清单完全相同的变更，不从数据库自行推断预期值。"""
        require(delta["page"]==number and delta["pageDigest"]==pin and digest(delta)==expected)
        for event in delta["events"]:
            task, run, stream = event["taskRef"], event["runRef"], event["streamRef"]
            require(task in self.tasks and event["eventId"] not in self.ids)
            self.ids.add(event["eventId"])
            require(self.streams.get(stream,(task,run,0))==(task,run,event["sequence"]-1))
            self.streams[stream]=(task,run,event["sequence"])
        for event in delta["consumed"]:
            require(self.confirmations.pop(event,None) is not None)
        for node in delta["changes"]:
            key = node["taskRef"],node["runRef"],node["stepRef"]
            attempt = node["attempt"]
            require(key[0] in self.tasks and self.operations.setdefault(node["operationRef"],key)==key)
            self.latest[key]=attempt
            self.nodes[key,attempt]=node

    def finish(self):
        require(not self.confirmations)
        return list(self.nodes.values())


def event_stamps(rows):
    """仅传递原始事件的稳定引用和规范摘要。"""
    return [dict(taskRef=e["taskRef"],runRef=e["runRef"],streamRef=e["streamRef"],
                 eventId=e["eventId"],sequence=e["sequence"],fingerprint=digest(e)) for e in rows]


def project(events, tasks, receipts=None):
    """兼容归档重算路径。"""
    state=StepProjection(tasks,receipts)
    state.apply(events)
    return state.finish()
