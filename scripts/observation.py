"""本机只读核对独立授权观察。严格区分采样进度、授权差异和撤权验收。"""
import argparse
import json
import math
from pathlib import Path
import time

ROUTES={"bootstrap","tenancy","overview","live"}
RESULTS={"match","central_only","local_only","mixed","busy","unavailable"}
MESSAGES={
    "preflight_failed":"授权预检失败，未进入采样",
    "unavailable":"中央授权调用不可用","busy":"中央授权并发已满","request_failed":"请求或响应校验失败",
    "running":"采样中","finishing":"等待撤权及资源回收","passed":"完整窗口、撤权和回收均已确认",
    "missing":"没有找到采样文件","invalid":"采样文件不完整或格式错误","gap":"序号或采样时间不连续",
    "stale":"下一轮已超时","mismatch":"入口缺失、重复或授权决定不一致",
    "unverified":"缺少本次完整撤权和回收结果，旧窗口需核验原始退出状态",
}


def diagnostic(diag):
    if not isinstance(diag,dict) or diag.get("kind") not in ("timeout","transport","http","assertion","response"):
        return None
    clean={"kind":diag["kind"]}
    for k in ("status","load_milli","gc_us","pool_us","pool_timeout","auth_errors","cpu_ns","peak_threads","busy_threads","pool_pending"):
        if type(diag.get(k)) is int and 0<=diag[k]<10**18:clean[k]=diag[k]
    if isinstance(diag.get("auth_failures"),dict):
        allowed={stage+"_"+reason for stage in ("context","scope")
                 for reason in ("connection","timeout","response","dependency","capacity","interrupted")}
        failures={k:v for k,v in diag["auth_failures"].items() if k in allowed and type(v) is int and 0<v<10**18}
        if failures:clean["auth_failures"]=failures
    if diag.get("decision") in RESULTS:clean["decision"]=diag["decision"]
    if diag.get("reason") in ("connection","timeout","response","dependency","capacity","interrupted"):
        clean["reason"]=diag["reason"]
    return clean


def summarize(root,now,smoke=False):
    duration,period,grace=(5,5,2) if smoke else (86400,60,30)
    expected=duration//period+1
    first=last=None
    times={route:[] for route in sorted(ROUTES)}
    stages={route:[] for route in sorted(ROUTES|{"renew"})}
    count=0
    def percentiles(samples,q):
        return {k:sorted(v)[math.ceil(q*len(v))-1] for k,v in samples.items() if v}
    def result(status):
        return dict(status=status,run=root.name,duration=duration,rounds=count,expected=expected,
                    matches=count*len(ROUTES),p95_us=percentiles(times,.95),p99_us=percentiles(times,.99),
                    max_us={k:max(v) for k,v in times.items() if v},stage_p95_us=percentiles(stages,.95),
                    stage_samples={k:len(v) for k,v in stages.items() if v})
    preflight=root/"monitor-preflight.json"
    if preflight.exists():
        if preflight.stat().st_size>4096 or (root/"monitor.jsonl").exists():return result("invalid")
        entry=json.loads(preflight.read_text())
        if not isinstance(entry,dict) or entry.get("duration")!=duration:return result("invalid")
        clean=diagnostic(entry)
        if not clean:return result("invalid")
        return dict(result("preflight_failed"),diagnostic=clean)
    with (root/"monitor.jsonl").open("rb") as source:
        while line:=source.readline(8193):
            if len(line)>8192 or not line.endswith(b"\n"):return result("invalid")
            row=json.loads(line)
            stamp=row["timestamp"]
            if type(stamp) not in (int,float) or not math.isfinite(stamp) or not 0<stamp<=now+1:
                return result("invalid")
            if first is None:first=stamp
            if (type(row["index"]) is not int or row["index"]!=count or count>=expected or
                (last is not None and stamp<=last) or abs(stamp-first-count*period)>grace):
                return result("gap")
            # 兼容旧版无阶段计时的窗口，缺少计时不推断为零。失败轮单列，不混入成功分位数。
            timing={}
            if "stage_us" in row:
                spans=row["stage_us"]
                if (not isinstance(spans,dict) or not set(spans)<=ROUTES|{"renew"}
                    or any(type(v) is not int or not 0<=v<10**15 for v in spans.values())):
                    return result("invalid")
                timing["stage_us"]=spans
            if "failed_request" in row:
                route=row["failed_request"]
                if route not in ROUTES|{"renew"} or "checks" in row:return result("invalid")
                if "diagnostic" in row:
                    diag=row["diagnostic"]
                    clean=diagnostic(diag)
                    if not clean:return result("invalid")
                    timing["diagnostic"]=clean
                return dict(result("request_failed"),failed_round=count+1,failed_at=stamp,route=route,**timing)
            checks=row["checks"]
            if (not isinstance(checks,list) or len(checks)!=len(ROUTES)
                or {item["route"] for item in checks}!=ROUTES):
                return result("mismatch")
            failures=[]
            for item in checks:
                if item["result"] not in RESULTS:return result("invalid")
                micros=str(item["micros"])
                if not micros.isascii() or not micros.isdigit() or len(micros)>15:
                    return result("invalid")
                if item["result"]!="match":
                    # 仅复制白名单中的字段，不回显上下文或异常原文。
                    failed=dict(route=item["route"],result=item["result"],micros=int(micros))
                    if item.get("reason") in {"connection","timeout","response","dependency","capacity","interrupted"}:
                        failed["reason"]=item["reason"]
                    failures.append(failed)
            if failures:
                if "diagnostic" in row:
                    clean=diagnostic(row["diagnostic"])
                    if not clean:return result("invalid")
                    timing["diagnostic"]=clean
                reasons={item["result"] for item in failures}
                status="unavailable" if "unavailable" in reasons else "busy"
                if reasons-{"busy","unavailable"}:status="mismatch"
                return dict(result(status),failed_round=count+1,failed_at=stamp,failures=failures,**timing)
            for item in checks:times[item["route"]].append(int(item["micros"]))
            for k,v in timing.get("stage_us",{}).items():stages[k].append(v)
            last=stamp
            count+=1
    proof=root/"monitor-result.json"
    if not count:return result("invalid")
    if count<expected:
        if proof.exists():return result("unverified")
        return result("stale" if now>first+count*period+grace else "running")
    if not proof.exists():
        return result("finishing" if now-last<120 else "unverified")
    with proof.open("rb") as f:
        data=f.read(2049)
    if len(data)>2048:return result("invalid")
    verified=dict(run=root.name,duration=duration,rounds=expected,last=last,route="overview",result="local_only")
    return result("passed" if json.loads(data)==verified else "unverified")


def window_duration(root):
    """新版按运行标记区分窗口，旧版优先读取撤权证明。缺少信息时交给逐轮校验。"""
    marker=root/"monitor-duration"
    if marker.exists():
        with marker.open("rb") as f:
            return {b"5":5,b"86400":86400}.get(f.read(6))
    proof=root/"monitor-result.json"
    if not proof.exists():return None
    with proof.open("rb") as f:
        data=f.read(2049)
    if len(data)>2048:return None
    try:
        record=json.loads(data)
    except ValueError:
        return None
    if isinstance(record,dict) and record.get("duration") in (5,86400):
        return record["duration"]
    return None


def latest(directory,smoke):
    duration=5 if smoke else 86400
    windows=sorted([*directory.glob("iam-*/monitor.jsonl"),*directory.glob("iam-*/monitor-preflight.json")],key=lambda p:p.stat().st_mtime_ns,reverse=True)
    for path in windows:
        if path.name=="monitor-preflight.json":
            if path.stat().st_size<=4096 and json.loads(path.read_text()).get("duration")==duration:return path.parent
            continue
        if window_duration(path.parent) in (None,duration):return path.parent
    raise FileNotFoundError


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path,nargs="?",help="指定 .local/iam-* 目录，默认取最近写入的窗口")
    parser.add_argument("--smoke",action="store_true",help="仅校验两轮短测，不计入 24 小时验收")
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args()
    try:
        root=args.directory or latest(Path(".local"),args.smoke)
        report=summarize(root,time.time(),args.smoke)
    except FileNotFoundError:
        report=dict(status="missing")
    except (OSError,ValueError,KeyError,TypeError,OverflowError):
        report=dict(status="invalid")
    status=report["status"]
    if args.json:print(json.dumps(report))
    else:
        print(MESSAGES[status])
        if "rounds" in report:
            print(f'{report["run"]} · {report["duration"]} 秒窗口 · {report["rounds"]}/{report["expected"]} 轮 · {report["matches"]} 次一致')
            print("各入口 P95（微秒）",report["p95_us"])
            print("各入口最大判权耗时（微秒）",report["max_us"])
            if report["stage_p95_us"]:print("业务请求及续期 P95（微秒）",report["stage_p95_us"])
            if "diagnostic" in report:print("失败诊断",report["diagnostic"])
            if "failed_round" in report:
                print(f'第 {report["failed_round"]} 轮',report.get("route") or report["failures"])
    return 0 if status=="passed" else 2 if status in ("running","finishing") else 1


if __name__=="__main__":
    raise SystemExit(main())
