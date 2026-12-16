"""检查逐秒入口可用性。以首次异常至下一次成功估计恢复时间，缺测时不推断恢复。"""
import argparse
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
import time


def summarize(rows, now, duration=86400):
    counts={name:Counter() for name in ("ready","pulse")}
    latency={name:[] for name in counts}
    first=last=None
    gaps=total=0
    active={}
    incidents=[]
    for row in rows:
        at=datetime.fromisoformat(row["time"]).timestamp()
        if first is None:
            first=at
        elif not 0<at-last<=1.5:
            gaps+=1
            active.clear()
        last=at
        total+=1
        for name,values in counts.items():
            sample=row[name]
            status=sample["status"]
            values[status]+=1
            if status=="ok":
                latency[name].append(sample["ms"])
                if name in active:
                    outage=active.pop(name)
                    outage["recovery_seconds"]=round(at-datetime.fromisoformat(outage["start"]).timestamp(),3)
            elif name not in active:
                active[name]=dict(probe=name,start=row["time"],status=status,recovery_seconds=None)
                incidents.append(active[name])
    if not total:
        raise ValueError("尚无逐秒采样")
    end=first+duration
    if min(now,end)-last>2:
        gaps+=1
    p95={k:sorted(v)[math.ceil(.95*len(v))-1] if v else None for k,v in latency.items()}
    p99={k:sorted(v)[math.ceil(.99*len(v))-1] if v else None for k,v in latency.items()}
    complete=now>=end and last>=end-2
    return dict(samples=total,counts=counts,p95_success_ms=p95,p99_success_ms=p99,gaps=gaps,
                window_start=first,window_end=end,last_sample=last,
                incidents=len(incidents),recent=incidents[-10:],completed=complete,
                passed=complete and not incidents and not gaps)


def read_report(path):
    with path.open() as history:
        return summarize((json.loads(line) for line in history if line.endswith("\n")),time.time())


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--watch",action="store_true")
    parser.add_argument("--post-upgrade",action="store_true")
    args=parser.parse_args()
    path=Path(".local/post-upgrade.jsonl" if args.post_upgrade else ".local/availability.jsonl")
    if args.watch:
        # 与采样进程分开写文件，监控中途退出时仍会留下缺测证据。
        with path.open() as history:
            end=datetime.fromisoformat(json.loads(history.readline())["time"]).timestamp()+86400
        while True:
            result=read_report(path)
            temp=path.with_suffix(".tmp")
            temp.write_text(json.dumps(result,indent=2))
            temp.replace(path.with_suffix(".report.json"))
            if time.time()>=end:
                break
            time.sleep(min(60,max(0,end-time.time())))
    else:
        result=read_report(path)
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1 if result["completed"] else 2)
