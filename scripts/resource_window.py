"""只读复盘已有 Prometheus 分钟窗口。仅输出进程分段和聚合，不生成历史日志。"""
import argparse
from collections import defaultdict
import json
import math
import statistics
import time
import urllib.parse

from availability import read_local

# 每分钟独立取样，范围选择器排除默认五分钟回看导致的伪连续。
FIELDS = {
    "started": 'last_over_time(process_start_time_seconds{job="java"}[1m]) or (last_over_time(nexus_process_start_millis{job="gateway"}[1m]) / 1000)',
    "heap": 'sum by(instance)(last_over_time(jvm_memory_used_bytes{job="java",area="heap"}[1m])) or last_over_time(nexus_heap_bytes{job="gateway"}[1m])',
    "fds": 'last_over_time(process_files_open_files{job="java"}[1m]) or last_over_time(nexus_open_fds{job="gateway"}[1m])',
    "connections": 'sum by(instance)(max_over_time(hikaricp_connections_active{job="java"}[1m])) or max_over_time(nexus_pool_acquired{job="gateway"}[1m])',
    "waiting": 'sum by(instance)(max_over_time(hikaricp_connections_pending{job="java"}[1m]))',
    "timeouts": 'sum by(instance)(last_over_time(hikaricp_connections_timeout_total{job="java"}[1m]))',
    "receipts": 'max_over_time(nexus_pending{job="gateway"}[1m])',
    "jobs": 'max_over_time(nexus_batch_queued{job="gateway"}[1m])',
    "receipt_age": 'max_over_time(nexus_usage_oldest_seconds{job="gateway"}[1m])',
    "job_age": 'max_over_time(nexus_batch_queue_age_seconds{job="gateway"}[1m])',
    "up": 'min_over_time(up{job=~"gateway|java"}[1m])',
    "scrapes": 'count_over_time(up{job=~"gateway|java"}[1m])',
}
GATEWAYS = {19102,19109}


def read_window(native, end, minutes):
    port = 19105 if native else 19205
    targets = GATEWAYS | {19100} | ({19101} if native else {19134,19135})
    windows = {target: defaultdict(dict) for target in targets}
    start = end - (minutes - 1) * 60
    expr = " or ".join(f'label_replace(({q}),"measure","{name}","instance",".+")' for name,q in FIELDS.items())
    # 每段最多两小时，保持查询和响应体上限。
    for offset in range(0, minutes, 120):
        args = urllib.parse.urlencode(dict(query=expr, start=start+offset*60,
                  end=min(end,start+(offset+119)*60), step=60))
        data = read_local(port,"/api/v1/query_range?"+args,limit=1024*1024)
        if data["status"]!="success" or data.get("warnings"):
            raise ValueError("指标读取不完整")
        for row in data["data"]["result"]:
            metric = row["metric"]
            target = int(metric["instance"].rsplit(":",1)[-1])
            name = metric["measure"]
            if target not in targets or name not in FIELDS:
                raise ValueError("出现未声明的实例或指标")
            for stamp,raw in row["values"]:
                minute,rem = divmod(stamp-start,60)
                value = float(raw)
                if rem or not offset<=minute<min(minutes,offset+120) or not math.isfinite(value) or value<0:
                    raise ValueError("采样越界")
                bucket = windows[target][minute]
                if name in bucket:
                    raise ValueError("重复指标")
                bucket[name] = value
    return windows


def segment(rows):
    """用首尾各十分之一的中位数抑制单次 GC 和瞬时尖峰，增长为复核信号。"""
    size = max(1,len(rows)//10)
    result = dict(minutes=len(rows),start=rows[0]["started"],peaks={},growth={},alerts=[])
    for field in sorted(set(rows[0])-{"started","up","scrapes"}):
        values = [r[field] for r in rows]
        result["peaks"][field] = max(values)
        first = statistics.median(values[:size])
        delta = statistics.median(values[-size:])-first
        result["growth"][field] = delta
        threshold = {"heap":max(64*1024**2,first*.5),"fds":max(32,first*.25),
                     "connections":4,"receipts":100,"jobs":100,"waiting":1}.get(field)
        if len(rows)>=60 and threshold is not None and delta>=threshold:
            result["alerts"].append(field)
        if field in {"receipt_age","job_age"} and max(values)>=120:
            result["alerts"].append(field)
        if field=="timeouts" and max(values)>values[0]:
            result["alerts"].append(field)
    return result


def summarize(target, samples, minutes):
    required = {"up","scrapes","started","heap","fds"}
    if target in GATEWAYS:
        required.update(("connections","receipts","jobs","receipt_age","job_age"))
    elif target!=19100:
        required.update(("connections","waiting","timeouts"))
    segments,group = [],[]
    gaps = down = restarts = 0
    previous = None
    continuous = 0
    for i in range(minutes):
        item = samples.get(i,{})
        valid = required.issubset(item) and item["up"] in (0,1) and item["scrapes"]>=10 and item["started"]>0
        if group and (not valid or item["started"]!=group[-1]["started"]):
            segments.append(segment(group))
            group = []
        if item.get("up")==0:
            down += 1
        if not valid:
            continuous = 0
            gaps += 1
            continue
        if previous is not None and previous!=item["started"]:
            restarts+=1
        previous=item["started"]
        continuous = (continuous+1 if group else 1) if item["up"] else 0
        group.append({k:item[k] for k in required})
    if group:
        segments.append(segment(group))
    # 区分采集中断和已知的进程重启。缺失的尾部不能算进本次部署的连续时间。
    return dict(gaps=gaps,down=down,observed=minutes-gaps,segments=len(segments),restarts=restarts,
                continuous=continuous,latest=segments[-1] if segments else None,
                alerts=sorted({a for s in segments for a in s["alerts"]}),
                complete=not gaps,stable=not gaps and not down and len(segments)==1 and not segments[0]["alerts"])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native",action="store_true")
    parser.add_argument("--minutes",type=int,default=1440)
    args=parser.parse_args()
    if not 1<=args.minutes<=4320:
        parser.error("窗口应为 1 至 4320 分钟")
    end=int(time.time()//60)*60
    windows=read_window(args.native,end,args.minutes)
    nodes={p:summarize(p,data,args.minutes) for p,data in windows.items()}
    stable=all(r["stable"] for r in nodes.values())
    continuous=min(r["continuous"] for r in nodes.values())
    print(json.dumps(dict(end=end,minutes=args.minutes,nodes=nodes,stable=stable,continuous=continuous,
                          full_day=stable and args.minutes>=1440)))
    return 0 if stable else 1


if __name__=="__main__":
    raise SystemExit(main())
