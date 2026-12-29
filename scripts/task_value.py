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
from task_economics import economics
from task_steps import pages, project, ref, TERMINAL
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


def calculate(snapshot, spec, events, timeline=None):
    fields(snapshot, "manifest data report")
    m, data = snapshot["manifest"], snapshot["data"]
    cost = versioned(m, data)
    require(cost == snapshot["report"] and cost["basis"] == "confirmed")
    extra = " receipts" if "receipts" in spec else ""
    if "publication" in spec:
        extra += " publication"
        publication=spec["publication"]
        fields(publication,"schema streamId batchRef sequence fromExclusive throughInclusive previousDigest archiveRef")
        require(publication["schema"]=="task-publication/1")
        require(str(UUID(ref(publication["streamId"])))==publication["streamId"])
        ref(publication["batchRef"])
        ref(publication["archiveRef"])
        integer(publication["sequence"],1)
        require(integer(publication["fromExclusive"])<integer(publication["throughInclusive"]))
        require(re.fullmatch("[a-f0-9]{64}",publication["previousDigest"]))
    fields(spec, "schema snapshot version definitionRevision observationSeconds steps handling finance" + extra)
    require(type(spec.get("receipts", [])) is list)
    require(spec["schema"] == "task-value/1" and spec["version"] == cost["version"])
    observation = integer(spec["observationSeconds"], 1)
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
    events = list(events)
    nodes = project(events, tasks, spec.get("receipts"))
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
    delivered, seen = defaultdict(list), set()
    for node in nodes:
        t = node["taskRef"]
        if node["state"] not in TERMINAL:
            unknown.add(t)
        if node["kind"] == "HUMAN":
            human.add(t)
        if node["kind"] not in ("INFERENCE", "SUMMARY"):
            continue
        req = node["refs"].get("requestId")
        if req is None:
            unknown.add(t)
            continue
        require(req not in seen and links.get(req) == (t, node["attempt"]))
        seen.add(req)
        if (node["kind"] == "INFERENCE" and node["state"] == "SUCCEEDED"
                and node["refs"].get("delivery") == "DELIVERED"):
            delivered[t].append((node["startedAt"], node["finishedAt"]))
    unknown.update(links[r][0] for r in links.keys() - seen)
    history = defaultdict(list)
    for row in sorted(data["outcomes"], key=lambda x: x["version"]):
        history[row["task"]].append(row)
        if row["status"] == "TRANSFERRED":
            human.add(row["task"])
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
        elif end["status"] == "SOLVED":
            if t in human:
                assisted.add(t)
            # v1 无同秒因果序号，只有最后一轮内完成的成功推理能够证明交付。
            elif opened is not None and t not in unknown and any(
                    opened < start <= finish < end["at"] for start, finish in delivered[t]):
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
                                                               sequence=event["sequence"], fingerprint=digest(event)))
    total = sum(n or 0 for n in amounts.values())
    complete = not reasons
    metrics = dict(roi=None, actualNano=None, netNano=None)
    if spec["finance"] is None:
        reasons.add("FINANCE_GAP")
    elif "schema" in spec["finance"]:
        metrics, gaps = economics(spec["finance"], tasks, total, seconds, len(ai)+len(assisted),
                                  len(ai), len(reopened), len(mature), complete)
        reasons.update(gaps)
    else:
        checked = finance(spec["finance"], total, seconds or 0)
        if complete:
            metrics = checked
    return dict(schema="task-value-report/1", calculator="episode-2", version=digest(dict(input=spec, calculator="episode-2")), windowVersion=cost["version"],
                definitionRevision=spec["definitionRevision"], decision="HOLD" if reasons else "REVIEW",
                reasonCodes=sorted(reasons), knownUsd=cost["knownUsd"], usdPerSolved=cost["usdPerSolved"],
                counts=dict(tasks=len(tasks), aiOnly=len(ai), assistedSolved=len(assisted), human=len(human),
                            reopened=len(reopened), observed=len(mature), unknown=len(unknown), steps=len(nodes)),
                assistedSeconds=seconds, usdPerAiOnly=str(Decimal(total).scaleb(-9) / len(ai)) if ai and complete else None,
                aiDirectNano=str(sum(n for r, n in amounts.items() if links[r][0] in ai)) if complete else None,
                **metrics)


def run(path, snapshot, pin, project_id, expected=None):
    raw = read(path)
    require(raw_digest(raw) == pin)
    spec = parse(raw)
    require(spec["steps"]["project"] == project_id)
    data = read(snapshot, 4 * MAX_BYTES)
    require(raw_digest(data) == spec["snapshot"])
    bundle = parse(data)
    timeline = []
    report = calculate(bundle, spec, pages(path.parent / "steps", spec["steps"]), timeline if expected is not None else None)
    if expected is not None:
        w = bundle["data"]["window"]
        entry = dict(publication=canonical(spec.get("publication",{})),inputDigest=pin,
                     projection=canonical(timeline), mapping=spec["steps"]["mappingRevision"],
                     source=spec["steps"]["source"], project=project_id, tenant=spec["steps"]["tenantRef"], app=spec["steps"]["app"],
                     start=w["start"], end=w["end"], cutoff=w["cutoff"], expected=integer(expected),
                     version=report["version"], windowVersion=report["windowVersion"], report=canonical(report))
        jar = Path(__file__).resolve().parents[1] / "control/target/control-1.0-SNAPSHOT.jar"
        proc = subprocess.run(["java", "-Dloader.main=ai.nexus.TaskValueImport", "-cp", str(jar),
                               "org.springframework.boot.loader.launch.PropertiesLauncher"],
                              input=canonical(entry).encode(), capture_output=True, timeout=35)
        require(proc.returncode == 0)
        report["revision"] = integer(int(proc.stdout.strip()), 1)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--pin", required=True)
    parser.add_argument("--project", type=int, required=True)
    parser.add_argument("--append-after", type=int, help="显式追加至已迁移的本地 PostgreSQL，首次填 0")
    args = parser.parse_args()
    try:
        report = run(args.manifest, args.snapshot, args.pin, args.project, args.append_after)
    except (subprocess.SubprocessError, ValueError, KeyError, AttributeError, TypeError, OSError, ArithmeticError, RecursionError):
        print('{"decision":"HOLD","reasonCodes":["INVALID_VALUE_EXPORT"]}')
        raise SystemExit(2)
    print(canonical(report))
    raise SystemExit(int(report["decision"] == "HOLD"))
