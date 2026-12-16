"""连续观察双网关版本、队列年龄和监控缺口。无模型费用，结果追加到本机日志。"""
import urllib.error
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
def fetch(url,timeout):
    with urllib.request.urlopen(url,timeout=timeout) as response:
        return json.load(response)


def docker_sample(diagnostics=None):
    """各阶段独立采样，入口失败也保留双节点指标。只记录错误分类，不记响应体。"""
    diag={} if diagnostics is None else diagnostics
    diag.clear()
    issues=diag["issues"]=[]
    def read(stage,url,timeout):
        before=time.monotonic()
        try:
            return fetch(url,timeout)
        except urllib.error.HTTPError as exc:
            issues.append(f"{stage}:http_{exc.code}")
        except (OSError,ValueError) as exc:
            issues.append(stage+":"+type(getattr(exc,"reason",exc)).__name__)
        finally:
            diag[stage+"_ms"]=round((time.monotonic()-before)*1000)

    def query(stage,expr):
        url="http://127.0.0.1:19205/api/v1/query?"+urllib.parse.urlencode({"query":expr})
        payload=read(stage,url,5)
        if payload is None:return []
        try:return payload["data"]["result"]
        except (KeyError,TypeError):
            issues.append(stage+":invalid")
            return []

    ready=read("ready","http://127.0.0.1:19220/ready",3)
    if type(ready) is int:diag["ready"]=ready
    if ready!=2:issues.append("gateway_not_ready")
    reports={"A":{},"B":{}}
    expr='{job="gateway",__name__=~"nexus_(policy|workers_online|batch_queue_age_seconds|batch_queued|budget_owner|pending|usage_oldest_seconds)|up"}'
    for row in query("metrics",expr):
        metric=row["metric"]
        value=float(row["value"][1])
        if not math.isfinite(value):
            issues.append("nonfinite")
            continue
        reports[metric["node"]][metric["__name__"].removeprefix("nexus_")]=value
    # 单独核对每个节点的采集时间，避免旧值掩盖宕机。
    ages={r["metric"]["node"]:float(r["value"][1]) for r in query("freshness",'time()-timestamp(up{job="gateway"})')}
    for node,r in reports.items():
        if not -2<=ages.get(node,999)<20:issues.append(node+":stale")
        if r.get("up")!=1:issues.append(node+":down")
        if r.get("workers_online",0)<2:issues.append(node+":workers")
        for key in ("batch_queue_age_seconds","usage_oldest_seconds"):
            if r.get(key,120)>=120:issues.append(node+":"+key)
    a,b=reports.values()
    if not a.get("policy",0)==b.get("policy",0)>0:issues.append("policy")
    if "budget_owner" not in a or a["budget_owner"]!=b.get("budget_owner"):issues.append("owner")
    return reports,not issues

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--minutes",type=float,default=1440)
    parser.add_argument("--interval",type=int,default=30)
    parser.add_argument("--docker",action="store_true")
    parser.add_argument("--resume",action="store_true")
    a=parser.parse_args()
    output=Path(".local/docker-soak.jsonl" if a.docker else ".local/soak.jsonl")
    if a.docker:
        lock=output.with_suffix(".lock").open("a")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    if a.minutes<=0 or a.interval<2:parser.error("指定正时长及至少两秒间隔")
    end=time.monotonic()+60*a.minutes
    bad=total=0
    if a.resume:
        if not a.docker:parser.error("仅 Docker 采样支持续跑")
        with output.open() as history:
            for line in history:
                previous=json.loads(line)
                if total==0:
                    elapsed=time.time()-datetime.fromisoformat(previous["time"]).timestamp()
                    end-=elapsed
                total+=1
                bad+=int(not previous["ok"])
    while time.monotonic()<end:
        diag={}
        try:rows,ok=docker_sample(diag) if a.docker else sample()
        except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
            rows,ok=[],False
            diag["issues"]=["sample:"+type(exc).__name__]
        with output.open("a") as f:
            f.write(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(),nodes=rows,ok=ok,**diag))+"\n")
        bad+=int(not ok);total+=1
        time.sleep(max(0,min(a.interval,end-time.monotonic())))
    print("samples",total,"degraded",bad)
    raise SystemExit(int(bad>0))
