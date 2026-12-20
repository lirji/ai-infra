"""本机只读核对独立授权观察。严格区分采样进度、授权差异和撤权验收。"""
import argparse
import json
import math
from pathlib import Path
import time

ROUTES={"bootstrap","tenancy","overview","live"}
MESSAGES={
    "running":"采样中","finishing":"等待撤权及资源回收","passed":"完整窗口、撤权和回收均已确认",
    "missing":"没有找到采样文件","invalid":"采样文件不完整或格式错误","gap":"序号或采样时间不连续",
    "stale":"下一轮已超时","mismatch":"入口缺失、重复或授权决定不一致",
    "unverified":"缺少本次完整撤权和回收结果，旧窗口需核验原始退出状态",
}


def summarize(root,now,smoke=False):
    duration,period,grace=(5,5,2) if smoke else (86400,60,30)
    expected=duration//period+1
    first=last=None
    times={route:[] for route in sorted(ROUTES)}
    count=0
    def result(status):
        return dict(status=status,run=root.name,duration=duration,rounds=count,expected=expected,
                    matches=count*len(ROUTES),p95_us={k:sorted(v)[math.ceil(.95*len(v))-1]
                                                    for k,v in times.items() if v})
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
            checks=row["checks"]
            if (not isinstance(checks,list) or len(checks)!=len(ROUTES)
                or {item["route"] for item in checks if item["result"]=="match"}!=ROUTES):
                return result("mismatch")
            for item in checks:
                micros=str(item["micros"])
                if not micros.isascii() or not micros.isdigit() or len(micros)>15:
                    return result("invalid")
            for item in checks:times[item["route"]].append(int(item["micros"]))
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


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path,nargs="?",help="指定 .local/iam-* 目录，默认取最近写入的窗口")
    parser.add_argument("--smoke",action="store_true",help="仅校验两轮短测，不计入 24 小时验收")
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args()
    try:
        root=args.directory
        if root is None:
            recent=max(Path(".local").glob("iam-*/monitor.jsonl"),key=lambda p:p.stat().st_mtime_ns,default=None)
            if recent is None:raise FileNotFoundError
            root=recent.parent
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
    return 0 if status=="passed" else 2 if status in ("running","finishing") else 1


if __name__=="__main__":
    raise SystemExit(main())
