"""连续观察双网关版本、队列年龄和监控缺口。无模型费用，结果追加到本机日志。"""
import argparse,json,time,urllib.request,urllib.parse,math,fcntl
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
def docker_sample():
    # 禁止用 Prometheus 回看窗口中的旧指标充当节点仍在线的证据。
    expr='{job="gateway",__name__=~"nexus_(policy|workers_online|batch_queue_age_seconds|batch_queued|budget_owner|pending|usage_oldest_seconds)|up"}'
    def query(expression):
        url="http://127.0.0.1:19205/api/v1/query?"+urllib.parse.urlencode({"query":expression})
        with urllib.request.urlopen(url,timeout=5) as response:
            return json.load(response)["data"]["result"]
    with urllib.request.urlopen("http://127.0.0.1:19220/ready",timeout=3) as response:
        ready=json.load(response)
    reports={"A":{},"B":{}}
    for row in query(expr):
        metric=row["metric"]
        value=float(row["value"][1])
        if not math.isfinite(value):raise ValueError("无效指标")
        reports[metric["node"]][metric["__name__"].removeprefix("nexus_")]=value
    ages=query('time()-timestamp(up{job="gateway"})')
    fresh=len(ages)==2 and all(-2<=float(r["value"][1])<20 for r in ages)
    a,b=reports.values()
    ok=ready==2 and fresh and a["policy"]==b["policy"]>0 and a["budget_owner"]==b["budget_owner"]
    return reports,ok and all(r["up"]==1 and r["workers_online"]>=2 and r["batch_queue_age_seconds"]<120 and r["usage_oldest_seconds"]<120 for r in reports.values())

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--minutes",type=float,default=1440)
    parser.add_argument("--interval",type=int,default=30)
    parser.add_argument("--docker",action="store_true")
    a=parser.parse_args()
    output=Path(".local/docker-soak.jsonl" if a.docker else ".local/soak.jsonl")
    if a.docker:
        lock=output.with_suffix(".lock").open("a")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    if a.minutes<=0 or a.interval<2:parser.error("指定正时长及至少两秒间隔")
    end=time.monotonic()+60*a.minutes
    bad=total=0
    while time.monotonic()<end:
        try:rows,ok=docker_sample() if a.docker else sample()
        except (OSError,ValueError,KeyError,TypeError,IndexError):rows,ok=[],False
        with output.open("a") as f:
            f.write(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(),nodes=rows,ok=ok))+"\n")
        bad+=int(not ok);total+=1
        time.sleep(max(0,min(a.interval,end-time.monotonic())))
    print("samples",total,"degraded",bad)
    raise SystemExit(int(bad>0))
