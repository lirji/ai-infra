"""将受限 I07 快照与独立固定的步骤、人工和财务输入核对。标准输出只提供汇总。"""
import argparse
import subprocess
import re
from uuid import UUID
from collections import defaultdict
from decimal import Decimal, localcontext
from pathlib import Path

from task_cost_import import versioned
from work_allocation import allocate
from task_delivery import confirmed_deliveries
from task_economics import economics
from task_steps import StepProjection, event_stamps, pages, checked_page, validate_packs, locate_pack, SCOPE, project, ref, TERMINAL
from v9_evaluation import canonical, digest, fields, integer, require, MAX_BYTES
from v9_readiness import parse, read, digest as raw_digest


def handling(rows, tasks, cutoff):
    """质检耗时计入成本，独立解决判定只看实质介入。"""
    human, unknown, seen = set(), set(), set()
    # 事件号用于传输去重，工作号用于核验同一人员的业务记录。
    logs, intervals = {}, defaultdict(list)
    for r in rows:
        traced = "workerRef" in r or "workRef" in r
        fields(r, "eventRef taskRef actorKind activity seconds at evidenceRef" +
               (" workerRef workRef" if traced else ""))
        task = r["taskRef"]
        require(task in tasks and tasks[task] <= integer(r["at"]) <= cutoff)
        ref(r["evidenceRef"])
        require(ref(r["eventRef"]) not in seen)
        seen.add(r["eventRef"])
        duration = integer(r["seconds"], 0, cutoff - tasks[task])
        require(r["activity"] in ("PROCESS", "ANSWER", "QA"))
        if r["actorKind"] == "HUMAN":
            if not traced:
                unknown.add(task)
            else:
                worker, work = ref(r["workerRef"]), ref(r["workRef"])
                start = r["at"]
                end = start + duration
                require(end <= cutoff)
                key = worker, work
                entry = task, start, end, r["activity"], r["evidenceRef"]
                if key in logs:
                    require(logs[key] == entry)
                else:
                    logs[key] = entry
                    intervals[worker].append((start, end, task))
            if r["activity"] != "QA":
                human.add(task)
        else:
            require(r["actorKind"] == "UNKNOWN")
            unknown.add(task)
    # 同人跨单重叠时无法推断分摊比例，保留待核状态，不按凭据引用去重。
    seconds = 0
    for entries in intervals.values():
        latest, previous = -1, None
        for start, end, task in sorted(entries):
            if end == start:
                continue
            if start < latest:
                unknown.update((task, previous))
            if end > latest:
                latest, previous = end, task
            seconds += end - start
    return human, unknown, None if unknown else seconds


def finance(f, total, seconds):
    fields(f, "revision evidenceRef toolNano infraNano allocatedNano laborNanoPerSecond baselineNano investmentNano")
    ref(f["revision"])
    ref(f["evidenceRef"])
    for key in f:
        if key.endswith(("Nano", "Second")):
            integer(f[key])
    actual = total + f["toolNano"] + f["infraNano"] + f["allocatedNano"] + seconds * f["laborNanoPerSecond"]
    net = f["baselineNano"] - actual
    with localcontext() as ctx:
        ctx.prec = 40
        return dict(actualNano=str(actual), netNano=str(net),
                    roi=str(Decimal(net) / f["investmentNano"]) if f["investmentNano"] else None)


DELTA = "task-publication/4"
PAGED = ("task-publication/2", "task-publication/3", DELTA)


def validate_source(snapshot,spec):
    """分段接收和完整核算共用相同的来源、映射和工单归属约束。"""
    fields(snapshot, "manifest data report")
    m, data = snapshot["manifest"], snapshot["data"]
    cost = versioned(m, data)
    require(cost == snapshot["report"] and cost["basis"] == "confirmed")
    extra = " receipts" if "receipts" in spec else ""
    if "publication" in spec:
        extra += " publication"
        publication=spec["publication"]
        paged=publication["schema"] in PAGED
        packed=publication["schema"] in ("task-publication/3",DELTA)
        incremental=publication["schema"]==DELTA
        fields(publication,"schema streamId batchRef sequence fromExclusive throughInclusive previousDigest archiveRef"+
               (" pageDigests" if paged else "")+(" packs" if packed else "")+(" projectionDigests" if incremental else ""))
        require(paged or publication["schema"]=="task-publication/1")
        if paged:
            if "delivery" in spec:
                extra+=" delivery"
            scope=spec["steps"]
            fields(scope,SCOPE+" pages through count sha256 cutoff")
            pins=publication["pageDigests"]
            require(type(pins) is list and len(pins)==integer(scope["pages"],1,1000))
            require(all(re.fullmatch("[a-f0-9]{64}",pin) for pin in pins) and pins[-1]==scope["sha256"])
            integer(scope["through"])
            integer(scope["count"])
            if incremental:
                changes=publication["projectionDigests"]
                require(type(changes) is list and len(changes)==len(pins))
                require(all(re.fullmatch("[a-f0-9]{64}",d) for d in changes))
            if packed:
                validate_packs(publication["packs"],pins,scope["count"])
            for k in ("source","tenantRef","app","mappingRevision"):
                ref(scope[k])
        require(str(UUID(ref(publication["streamId"])))==publication["streamId"])
        ref(publication["batchRef"])
        ref(publication["archiveRef"])
        integer(publication["sequence"],1)
        require(integer(publication["fromExclusive"])<integer(publication["throughInclusive"]))
        require(re.fullmatch("[a-f0-9]{64}",publication["previousDigest"]))
    fields(spec, "schema snapshot version definitionRevision observationSeconds steps handling finance" + extra)
    require(type(spec.get("receipts", [])) is list)
    require(spec["schema"] == "task-value/1" and spec["version"] == cost["version"])
    integer(spec["observationSeconds"], 1)
    ref(spec["definitionRevision"])
    w = data["window"]
    s = spec["steps"]
    require(m["project"] == integer(s["project"], 1))
    require(all(w[k] == m[k] for k in ("source", "start", "end")))
    require(w["source"] != s["source"])
    for k, key in (("tenant", "tenantRef"), ("project", "project"), ("app", "app"),
                   ("mappingRevision", "mappingRevision"), ("cutoff", "cutoff")):
        require(m[k] == s[key])
    require(w["cutoff"] == s["cutoff"])
    tasks = {}
    for t in w["tasks"]:
        require((t["tenant"], t["project"], t["app"]) == (m["tenant"], m["project"], m["app"]))
        tasks[ref(t["task"])] = t["created"]
    return cost,tasks


def calculate(snapshot, spec, events, timeline=None, *, restored=None, request_nodes=None):
    cost,tasks=validate_source(snapshot,spec)
    m,data=snapshot["manifest"],snapshot["data"]
    w,s=data["window"],spec["steps"]
    observation=spec["observationSeconds"]
    if restored is None:
        events = list(events)
        nodes = project(events, tasks, spec.get("receipts"))
    else:
        # 仅内部封口路径允许使用已经逐页验过的状态，检查与重建始终走原始归档。
        require(spec["publication"]["schema"]==DELTA and restored.tasks==tasks)
        nodes = restored.finish()
    h = spec["handling"]
    fields(h, "source revision cutoff complete rows"+(" schema allocations" if "schema" in h else ""))
    require(ref(h["source"]) not in (s["source"], w["source"]))
    ref(h["revision"])
    require(type(h["complete"]) is bool and type(h["rows"]) is list)
    cutoff = integer(h["cutoff"], 0, w["cutoff"])
    if "schema" in h:
        human, unknown, totals = allocate(h,tasks,cutoff)
        seconds = None if totals is None else sum(totals.values())
    else:
        human, unknown, seconds = handling(h["rows"], tasks, cutoff)
    reasons = {"LABOR_UNVERIFIED"} if seconds is None else set()
    if not h["complete"] or cutoff != w["cutoff"]:
        reasons.add("HANDLING_GAP")
        unknown.update(tasks)
    if cost["decision"] != "REVIEW":
        reasons.add("COST_GAP")
    links = {r["request"]: (r["task"], r["attempt"]) for r in w["links"]}
    amounts = {r["id"]: r["nanoUsd"] for r in data["usage"]}
    delivered, seen = defaultdict(dict), set()
    for node in nodes:
        t = node["taskRef"]
        if node["state"] not in TERMINAL:
            unknown.add(t)
        if node["kind"] == "HUMAN":
            human.add(t)
        if node["kind"] not in ("INFERENCE", "SUMMARY"):
            continue
        req = node["refs"].get("requestId")
        # 仅在跨窗核销时保留最终节点，未决后同号查单不能计成第二次执行。
        if request_nodes is not None and req:
            require(req not in request_nodes)
            request_nodes[req]={k:node[k] for k in ("taskRef","operationRef","stepRef","runRef","parentRef",
                                                     "attempt","kind","state","startedAt")}
        if req is None:
            unknown.add(t)
            continue
        require(req not in seen and links.get(req) == (t, node["attempt"]))
        seen.add(req)
        if (node["kind"] == "INFERENCE" and node["state"] == "SUCCEEDED"
                and node["refs"].get("delivery") == "DELIVERED"):
            delivered[t][req]=node
    unknown.update(links[r][0] for r in links.keys() - seen)
    history = defaultdict(list)
    for row in sorted(data["outcomes"], key=lambda x: x["version"]):
        history[row["task"]].append(row)
        if row["status"] == "TRANSFERRED":
            human.add(row["task"])
    strict=spec.get("publication",{}).get("schema") in PAGED
    proofs=confirmed_deliveries(spec.get("delivery"),s,w["source"],h["source"],tasks,delivered,history)
    solved=set()
    unsolved=set()
    ai, assisted, mature, reopened = set(), set(), set(), set()
    for t in tasks:
        end = history[t][-1] if history[t] else None
        opened = None
        closed = False
        for r in history[t]:
            if r["status"] in ("OPEN", "REOPENED"):
                opened = r["at"]
            if r["status"] in ("SOLVED", "UNSOLVED"):
                closed = r["at"] + observation
                if closed <= w["cutoff"]:
                    mature.add(t)
            elif r["status"] == "REOPENED" and r["at"] <= closed <= w["cutoff"]:
                reopened.add(t)
        if not end or end["status"] not in ("SOLVED", "UNSOLVED") or closed > w["cutoff"]:
            unknown.add(t)
        elif end["status"]=="UNSOLVED":
            unsolved.add(t)
        elif end["status"] == "SOLVED":
            solved.add(t)
            if t in human:
                assisted.add(t)
            elif strict and t not in proofs:
                reasons.add("DELIVERY_UNVERIFIED")
                unknown.add(t)
            elif strict and t in proofs and t not in unknown:
                # 这里的凭据已经核对本轮实际请求，不能再用另一个成功请求代替。
                ai.add(t)
            elif not strict and opened is not None and t not in unknown and any(
                    opened < n["startedAt"] <= n["finishedAt"] < end["at"] for n in delivered[t].values()):
                ai.add(t)
            else:
                unknown.add(t)
    if unknown:
        reasons.add("OUTCOME_OR_STEP_GAP")
    if timeline is not None:
        # 只发送可展示的步骤引用。原文、工具参数、金额与完整凭据不进入任务投影。
        projected = {}
        for t in sorted(tasks):
            state = history[t][-1]["status"] if history[t] else "UNKNOWN"
            item = dict(taskRef=t, openedAt=tasks[t], businessState=state, complete=t not in unknown,
                        assisted=True if t in human else (None if t in unknown else False), steps=[], events=[], requests=[])
            if t in ai and strict:
                item["delivery"]=proofs[t]
            projected[t] = item
            timeline.append(item)
        for request, (task, attempt) in links.items():
            projected[task]["requests"].append(dict(id=request, attempt=attempt))
        for node in nodes:
            row = {k:node.get(k) for k in ("runRef","stepRef","parentRef","attempt","kind","state","startedAt","finishedAt")}
            row["refs"] = node["refs"]
            projected[node["taskRef"]]["steps"].append(row)
        for event in events:
            projected[event["taskRef"]]["events"].append(dict(eventId=event["eventId"], streamRef=event["streamRef"],
                                                               sequence=event["sequence"], fingerprint=event["fingerprint"] if restored else digest(event)))
    total = sum(n or 0 for n in amounts.values())
    complete = not reasons
    metrics = dict(roi=None, actualNano=None, netNano=None)
    if spec["finance"] is None:
        reasons.add("FINANCE_GAP")
    elif "schema" in spec["finance"]:
        metrics, gaps = economics(spec["finance"], tasks, total, seconds, len(ai)+len(assisted),
                                  len(ai), len(reopened), len(mature), complete,
                                  window=w,projected=projected if timeline is not None else None)
        reasons.update(gaps)
    else:
        checked = finance(spec["finance"], total, seconds or 0)
        if complete:
            metrics = checked
    calculator="episode-3" if strict else "episode-2"
    if strict and (spec.get("delivery") or {}).get("schema")=="task-delivery/2":
        calculator="episode-4"
    outcomes=dict(matureSolved=len(solved),matureUnsolved=len(unsolved),
                  immatureOrMissing=len(tasks)-len(solved)-len(unsolved),
                  unattributed=len(solved-ai-assisted)) if strict else {}
    return dict(schema="task-value-report/1", calculator=calculator, version=digest(dict(input=spec, calculator=calculator)), windowVersion=cost["version"],
                definitionRevision=spec["definitionRevision"], decision="HOLD" if reasons else "REVIEW",
                reasonCodes=sorted(reasons), knownUsd=cost["knownUsd"], usdPerSolved=cost["usdPerSolved"],
                counts=dict(tasks=len(tasks), aiOnly=len(ai), assistedSolved=len(assisted), human=len(human),
                            reopened=len(reopened), observed=len(mature), unknown=len(unknown), steps=len(nodes),**outcomes),
                assistedSeconds=seconds, usdPerAiOnly=str(Decimal(total).scaleb(-9) / len(ai)) if ai and complete else None,
                aiDirectNano=str(sum(n for r, n in amounts.items() if links[r][0] in ai)) if complete else None,
                **metrics)


class ImportFailure(ValueError):
    """只携带允许对外返回的固定错误码。"""


def projection_frames(entry, timeline):
    """管道用四字节网络序长度隔开每个工单。头部总数来自核算结果。"""
    payload=bytearray()
    total=0
    for index,item in enumerate([entry,*timeline]):
        part=canonical(item).encode()
        if index:
            total+=len(part)
        if not part or len(part)>8*1024**2 or total>4*MAX_BYTES or index>500:
            raise ImportFailure("TASK_IMPORT_REJECTED")
        payload.extend(len(part).to_bytes(4,"big"))
        payload.extend(part)
    return payload


def submit(entry, timeline=None):
    """只有内部读取子进程返回一页变更，公开命令只输出摘要和回执。"""
    jar=Path(__file__).resolve().parents[1]/"control/target/control-1.0-SNAPSHOT.jar"
    reader=entry.get("action")=="LOAD_DELTA"
    main="TaskDeltaRead" if reader else "TaskValueImport"
    framed=timeline is not None
    encoded=projection_frames(entry,timeline) if framed else canonical(entry).encode()
    if not framed and len(encoded)>MAX_BYTES:
        raise ImportFailure("TASK_IMPORT_REJECTED")
    try:
        proc=subprocess.run(["java","-Dloader.main=ai.nexus."+main,"-cp",str(jar),
                             "org.springframework.boot.loader.launch.PropertiesLauncher"]+(["--frames"] if framed else []),
                            input=encoded,capture_output=True,timeout=90 if framed else 35)
    except subprocess.TimeoutExpired:
        raise ImportFailure("TASK_COMMIT_UNKNOWN") from None
    if proc.returncode:
        known={"TASK_DB_CONSTRAINT","TASK_DB_UNKNOWN","TASK_DB_LOCK","TASK_DB_CONCURRENCY","TASK_DB_CANCELED",
               "TASK_DB_FAILED","TASK_IMPORT_REJECTED","TASK_VALUE_IMPORT_FAILED"}
        lines=proc.stderr.decode(errors="replace").splitlines()
        reason=lines[-1] if lines and lines[-1] in known else "TASK_COMMIT_UNKNOWN"
        raise ImportFailure(reason)
    if reader:
        rows=proc.stdout.splitlines()
        require(len(rows)==entry["expected"]-entry["start"]+1)
        require(all(len(row)<=8*1024**2 for row in rows))
        return (parse(row) for row in rows)
    if entry["action"]=="ROUTE":
        route=parse(proc.stdout)
        fields(route,"mode generation")
        integer(route["generation"],1)
        require(route["mode"] in ("ARCHIVE","DELTA"))
        return route
    if entry["action"]=="PROGRESS":
        result=parse(proc.stdout)
        fields(result,"acceptedPages publishedRevision")
        integer(result["acceptedPages"],0,1000)
        if result["publishedRevision"] is not None:
            integer(result["publishedRevision"],1)
        return result
    return integer(int(proc.stdout.strip()))


def run(path, snapshot, pin, project_id, expected=None, *, stage=None, projection_action=None):
    raw = read(path)
    require(raw_digest(raw) == pin)
    spec = parse(raw)
    require(spec["steps"]["project"] == project_id)
    data = read(snapshot, 4 * MAX_BYTES)
    require(raw_digest(data) == spec["snapshot"])
    bundle = parse(data)
    scope=spec["steps"]
    pub=spec.get("publication",{})
    pins=pub.get("pageDigests")
    require(sum(v is not None for v in (expected,stage,projection_action))<=1)
    require(projection_action in (None,"CHECK","REBUILD","COMPARE"))
    if stage is not None or projection_action:
        require(pub["schema"] in PAGED)
    common=dict(publication=canonical(pub),inputDigest=pin,mapping=scope["mappingRevision"],
                source=scope["source"],project=project_id,tenant=scope["tenantRef"],app=scope["app"],
                cutoff=scope["cutoff"])
    incremental=pub.get("schema")==DELTA
    comparing=projection_action=="COMPARE"
    require(not comparing or incremental)
    if stage is not None or (incremental and expected is not None) or comparing:
        _,tasks=validate_source(bundle,spec)
        members=canonical([dict(taskRef=t) for t in sorted(tasks)])

    def resume(count,collect=False):
        if not incremental:
            return None, []
        state=StepProjection(tasks,spec.get("receipts"))
        stamps=[]
        for start in range(1,count+1,8):
            deltas=submit(dict(common,action="LOAD_DELTA",report="{}",version="",windowVersion="",
                               start=start,end=0,expected=min(start+7,count),projection=members))
            for i,delta in enumerate(deltas,start):
                state.restore(delta,i,pins[i-1],pub["projectionDigests"][i-1])
                if collect:
                    stamps.extend(delta["events"])
        return state,stamps

    def accept(i,state):
        root,pack=locate_pack(path.parent/"steps",pub.get("packs"),i)
        header,page_pin,size,rows=checked_page(root,scope,i,pins[i-2] if i>1 else None)
        require(page_pin==pins[i-1])
        require(len({e["eventId"] for e in rows})==len(rows))
        for e in rows:
            require(tasks[e["taskRef"]]<=e["occurredAt"] and e["state"] in TERMINAL|{"STARTED","UNKNOWN"})
        # 指纹仅覆盖已校验的原件，不向数据库传递步骤正文。
        delta=state.page(rows,i,page_pin) if state else None
        stamps=delta["events"] if state else event_stamps(rows)
        page=dict(events=stamps,number=i,ref=header["batchId"],digest=page_pin,size=size,rows=len(rows),
                  start=header["fromExclusive"],end=header["throughInclusive"],
                  total=scope["count"],through=scope["through"])
        if state:
            require(digest(delta)==pub["projectionDigests"][i-1])
            page["delta"]=canonical(delta)
            require(len(page["delta"].encode())<=8*1024**2)
            if i==len(pins):
                state.finish()
        if pack:
            page.update(packFirst=pack["firstPage"],packLast=pack["lastPage"],
                        packBytes=pack["bytes"],packRows=pack["rows"])
        index=submit(dict(common,action="STAGE",report=canonical(page),version="",windowVersion="",
                          start=0,end=0,expected=0,projection=members))
        require(index==i)

    if stage is not None:
        if stage in ("STATUS","RESUME"):
            progress=submit(dict(common,action="PROGRESS",report="{}",version="",windowVersion="",
                                 start=0,end=0,expected=0,projection=members))
            received=progress["acceptedPages"]
            require(received<=len(pins))
            if progress["publishedRevision"] is not None:
                require(received==len(pins))
                return dict(progress,decision="PUBLISHED",nextPage=None,inputDigest=pin)
            if stage=="RESUME" and received<len(pins):
                state,_=resume(received)
                for number in range(received+1,len(pins)+1):
                    accept(number,state)
                    received=number
            return dict(decision="STAGED" if received==len(pins) else "HOLD",acceptedPages=received,
                        nextPage=received+1 if received<len(pins) else None,inputDigest=pin,publishedRevision=None)
        i=integer(stage,1,len(pins))
        state,_=resume(i-1)
        accept(i,state)
        return dict(decision="STAGED",page=i,inputDigest=pin)
    timeline=[]
    writing=expected is not None or projection_action is not None
    route=None
    if incremental and (expected is not None or comparing):
        route=submit(dict(common,action="ROUTE",report="{}",version="",windowVersion="",
                          start=0,end=0,expected=0,projection=members))
        common["publication"]=canonical(dict(pub,route=route))
    if route and route["mode"]=="DELTA" and not comparing:
        state,stamps=resume(len(pins),True)
        require(len(stamps)==scope["count"])
        report=calculate(bundle,spec,stamps,timeline,restored=state)
    else:
        report=calculate(bundle,spec,pages(path.parent/"steps",scope,pins,pub.get("packs")),timeline if writing else None)
    if comparing:
        # 仅比较相同输入，覆盖报告、工单顺序、步骤、请求绑定、送达和事件指纹。
        state,stamps=resume(len(pins),True)
        require(len(stamps)==scope["count"])
        other=[]
        candidate=calculate(bundle,spec,stamps,other,restored=state)
        archive_digest=digest([report,[digest(task) for task in timeline]])
        delta_digest=digest([candidate,[digest(task) for task in other]])
        common["publication"]=canonical(dict(pub,route=route,archiveDigest=archive_digest,deltaDigest=delta_digest))
    if writing:
        w=bundle["data"]["window"]
        entry=dict(common,action=projection_action or "APPEND",projection="@frames" if incremental else canonical(timeline),
                   start=w["start"],end=w["end"],expected=integer(expected) if expected is not None else 0,
                   version=report["version"],windowVersion=report["windowVersion"],report=canonical(report))
        value=submit(entry,timeline) if incremental else submit(entry)
        if comparing:
            same=archive_digest==delta_digest
            return dict(decision="REVIEW" if same and value==0 else "HOLD",action="COMPARE",
                        matched=same,affected=value,version=report["version"],generation=route["generation"])
        if projection_action:
            return dict(decision="HOLD" if projection_action=="CHECK" and value else "REVIEW",
                        action=projection_action,affected=value,version=report["version"])
        report["revision"]=integer(value,1)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--pin", required=True)
    parser.add_argument("--project", type=int, required=True)
    actions=parser.add_mutually_exclusive_group()
    actions.add_argument("--page-status",dest="stage_page",action="store_const",const="STATUS",help="查询连续页数")
    actions.add_argument("--resume-pages",dest="stage_page",action="store_const",const="RESUME",help="从首个缺页续传")
    actions.add_argument("--stage-page",type=int,help="登记已归档的单页，不发布窗口")
    actions.add_argument("--compare-projection",dest="action",action="store_const",const="COMPARE",help="核对第四版归档与增量投影并登记")
    actions.add_argument("--check-projection",dest="action",action="store_const",const="CHECK",help="比对原投影")
    actions.add_argument("--rebuild-projection",dest="action",action="store_const",const="REBUILD",help="从已核原件修复原修订")
    actions.add_argument("--append-after", type=int, help="显式追加至已迁移的本地 PostgreSQL，首次填 0")
    args = parser.parse_args()
    try:
        report = run(args.manifest, args.snapshot, args.pin, args.project, args.append_after,stage=args.stage_page,projection_action=args.action)
    except ImportFailure as failure:
        print(canonical(dict(decision="HOLD",reasonCodes=[str(failure)])))
        raise SystemExit(2)
    except (subprocess.SubprocessError, ValueError, KeyError, AttributeError, TypeError, OSError, ArithmeticError, RecursionError):
        print('{"decision":"HOLD","reasonCodes":["INVALID_VALUE_EXPORT"]}')
        raise SystemExit(2)
    print(canonical(report))
    raise SystemExit(int(report["decision"] == "HOLD"))
