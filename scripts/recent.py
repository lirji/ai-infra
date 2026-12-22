"""只取本机最近一小时的固定 Java 指标。独立报告缺测、重启及异常，不留原始标签或日志。"""
from collections import defaultdict
import math
import time
from urllib.parse import urlencode

from availability import read_local

COUNTERS={
    "nexus_identity_rejected_total":"identity_rejected",
    "nexus_identity_queue_timeouts_total":"queue_timeouts",
    "nexus_admin_read_rejected_total":"read_rejected",
    "nexus_auth_failures_total":"auth_failures",
    "nexus_maintenance_errors_total":"maintenance_errors",
    "hikaricp_connections_timeout_total":"db_timeouts",
}
GAUGES={
    "scrape_duration_seconds":("scrape_ms",1000),
    "process_cpu_usage":("cpu_pct",100),
    "system_cpu_usage":("system_cpu_pct",100),
    "system_load_average_1m":("system_load_1m",1),
    "jvm_gc_pause_seconds_max":("gc_ms",1000),
    "nexus_maintenance_delay_seconds_max":("scheduler_lag_ms",1000),
    "hikaricp_connections_pending":("waiting",1),
    "hikaricp_connections_acquire_seconds_max":("acquire_ms",1000),
    "nexus_summary_oldest_seconds":("backlog_seconds",1),
}
NAMES=sorted({"up","process_start_time_seconds",*GAUGES,*COUNTERS})


def delta(values):
    # 每个标签组合单独处理重置。窗口左端以前的累计值不算作本小时异常。
    return sum(b-a if b>=a else b for a,b in zip(values,values[1:]))


def summarize(rows,end,edge):
    peaks=defaultdict(dict)
    failures=defaultdict(int)
    starts=[]
    up={}
    coverage={}
    first_seen=[]
    for row in rows:
        name=row["metric"]["__name__"]
        points=[(float(t),float(v)) for t,v in row["values"]]
        if not points or any(not math.isfinite(v) or not end-3600<=t<=end for t,v in points):
            raise ValueError("无效采集样本")
        if any(a[0]>=b[0] for a,b in zip(points,points[1:])):raise ValueError("采集时间倒序")
        values=[v for _,v in points]
        coverage.setdefault(name,set()).update(t for t,_ in points)
        if name=="up":
            if up or not set(values)<={0,1}:raise ValueError("目标重复或状态无效")
            up=dict(points)
        elif name=="process_start_time_seconds":
            if starts:raise ValueError("进程重复")
            starts=values
        elif name in COUNTERS:
            if any(v<0 or not v.is_integer() for v in values):raise ValueError("计数器无效")
            failures[COUNTERS[name]]+=int(delta(values))
            first_seen.append((COUNTERS[name],points[0]))
        elif name in GAUGES:
            key,scale=GAUGES[name]
            for t,v in points:
                if v>=0:peaks[key][t]=max(peaks[key].get(t,0),v*scale)
    # 错误标签可能直到首个失败才创建。只有该指标在此前的成功采集中确实不存在时才计入首值。
    first_up=next((t for t,v in up.items() if v),end)
    for field,(stamp,value) in first_seen:
        if first_up+2<stamp:failures[field]+=int(value)
    times=[end-3600,*up,end]
    gap=max(b-a for a,b in zip(times,times[1:]))
    required={"up","process_start_time_seconds","scrape_duration_seconds","process_cpu_usage"}
    required.update({"nexus_identity_rejected_total","nexus_identity_queue_timeouts_total"} if edge else
                    {"hikaricp_connections_timeout_total","nexus_maintenance_errors_total","nexus_admin_read_rejected_total"})
    missing=sorted(k for k in required if not up or set(up)-coverage.get(k,set()))
    failed=sum(v==0 for v in up.values())
    restarts=sum(a!=b for a,b in zip(starts,starts[1:]))
    peak={k:round(max(v.values()),2) for k,v in peaks.items() if v}
    durations=sorted(peaks["scrape_ms"].values())
    slow=sorted((t for t,v in peaks["scrape_ms"].items() if v>=1000 or up.get(t)==0),reverse=True)
    # 同一次抓取失败通常没有 JVM 数据。附上前后 10 秒的峰值，不能据此判定因果。
    nearby=[dict(at=int(t),failed=up.get(t)==0,peaks={
        k:round(max(near),2) for k,series in peaks.items()
        if (near:=[v for ts,v in series.items() if abs(ts-t)<=10])}) for t in slow[:3]]
    status="incomplete" if missing or gap>7.5 or restarts else (
        "review" if failed or slow or any(failures.values()) or peak.get("backlog_seconds",0)>60
        or peak.get("acquire_ms",0)>=1000 or peak.get("scheduler_lag_ms",0)>=1000 else "ok")
    return dict(status=status,samples=len(up),missing=missing,max_gap_s=round(gap,2),restarts=restarts,
                failed=failed,slow_or_failed=len(slow),events=dict(failures),peak=peak,
                scrape_p95_ms=round(durations[math.ceil(.95*len(durations))-1],2) if durations else None,
                recent_slow=nearby)


def recent(native):
    port=19105 if native else 19205
    host="host.docker.internal" if native else "127.0.0.1"
    end=int(time.time())-5
    nodes={}
    for target in ((19100,19101) if native else (19100,19134,19135)):
        selector='{job="java",instance="'+host+':'+str(target)+'",__name__=~"'+"|".join(NAMES)+'"}[60m]'
        query=urlencode({"query":selector,"time":end})
        result=read_local(port,"/api/v1/query?"+query,limit=4*1024*1024)
        if result.get("warnings") or result["status"]!="success":raise ValueError("采集不完整")
        nodes[target]=summarize(result["data"]["result"],end,target==19100)
    statuses={v["status"] for v in nodes.values()}
    return dict(status="incomplete" if "incomplete" in statuses else "review" if "review" in statuses else "ok",
                end=end,nodes=nodes)
