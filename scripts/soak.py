"""连续观察双网关版本、队列年龄和监控缺口。无模型费用，结果追加到本机日志。"""
import argparse,json,time,urllib.request
from pathlib import Path
from datetime import datetime,timezone
def sample():
    reports=[]
    for port in (19102,19109):
        with urllib.request.urlopen("http://127.0.0.1:%s/metrics"%port,timeout=3) as r:
            lines=r.read().decode().splitlines()
        m={a:float(b) for line in lines if line.startswith("nexus_") and len(line.split())==2 for a,b in [line.split()]}
        reports.append({k:m["nexus_"+k] for k in ("policy","workers_online","batch_queued","batch_queue_age_seconds")})
    healthy=reports[0]["policy"]==reports[1]["policy"]>0 and all(x["workers_online"]>=2 and x["batch_queue_age_seconds"]<120 for x in reports)
    return reports,healthy
if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--minutes",type=float,default=1440)
    parser.add_argument("--interval",type=int,default=30)
    a=parser.parse_args()
    if a.minutes<=0 or a.interval<2:parser.error("指定正时长及至少两秒间隔")
    end=time.monotonic()+60*a.minutes
    bad=total=0
    while time.monotonic()<end:
        try:rows,ok=sample()
        except (OSError,ValueError,KeyError):rows,ok=[],False
        with Path(".local/soak.jsonl").open("a") as f:
            f.write(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(),nodes=rows,ok=ok))+"\n")
        bad+=int(not ok);total+=1
        time.sleep(max(0,min(a.interval,end-time.monotonic())))
    print("samples",total,"degraded",bad)
    raise SystemExit(int(bad>0))
