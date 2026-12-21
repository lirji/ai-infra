"""只读复盘已有 Prometheus 分钟窗口。仅输出进程分段和聚合，不生成历史日志。"""
import argparse
from collections import defaultdict
import json
import math
import statistics
import time
import urllib.parse

from availability import read_local

# 每个来源同时生成数值与采集密度查询。范围选择器避免默认五分钟回看造成的伪连续。
MIN_SAMPLES=10
GATEWAYS={19102,19109}
START_JAVA='process_start_time_seconds{job="java"}'
START_GO='nexus_process_start_millis{job="gateway"}'
HEAP='jvm_memory_used_bytes{job="java",area="heap"}'
# 只对池、堆分区求和。计算采集密度时必须取最少的分区，不能用其他分区的样本填补。
SOURCES={
    "started": (START_JAVA,START_GO),
    "heap": (HEAP,'nexus_heap_bytes{job="gateway"}'),
    "fds": ('process_files_open_files{job="java"}','nexus_open_fds{job="gateway"}'),
    "connections": ('hikaricp_connections_active{job="java"}','nexus_pool_acquired{job="gateway"}'),
    "waiting": ('hikaricp_connections_pending{job="java"}',),
    "timeouts": ('hikaricp_connections_timeout_total{job="java"}',),
    "receipts": ('nexus_pending{job="gateway"}',),
    "jobs": ('nexus_batch_queued{job="gateway"}',),
    "receipt_age": ('nexus_usage_oldest_seconds{job="gateway"}',),
    "job_age": ('nexus_batch_queue_age_seconds{job="gateway"}',),
}


def queries():
    fields={
        "up":'min_over_time(up{job=~"gateway|java"}[1m])',
        "scrapes":'count_over_time(up{job=~"gateway|java"}[1m])',
        "changes":f'changes({START_JAVA}[1m]) or changes({START_GO}[1m])',
        "earliest":f'min_over_time({START_JAVA}[1m]) or (min_over_time({START_GO}[1m]) / 1000)',
        "regions":f'count by(instance)(count_over_time({HEAP}[1m]))',
    }
    for field,selectors in SOURCES.items():
        values=[]
        count=[]
        for selector in selectors:
            operation="last" if field in ("started","heap","fds","timeouts") else "max"
            expr=f"{operation}_over_time({selector}[1m])"
            if selector==START_GO:expr=f"({expr} / 1000)"
            if selector==HEAP or selector.startswith("hikaricp_"):
                expr=f"sum by(instance)({expr})"
            values.append(expr)
            count.append(f"min by(instance)(count_over_time({selector}[1m]))")
        fields[field]=" or ".join(values)
        fields[field+"_samples"]=" or ".join(count)
    return fields


FIELDS=queries()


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
    for field in sorted(set(rows[0])-{"started"}):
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


def required_fields(target):
    fields={"started","heap","fds"}
    if target in GATEWAYS:
        fields.update(("connections","receipts","jobs","receipt_age","job_age"))
    elif target!=19100:
        fields.update(("connections","waiting","timeouts"))
    return fields


def summarize(target,samples,minutes):
    required=required_fields(target)
    segments,group=[],[]
    missing=sparse=down=mixed=restarts=0
    previous=None
    incomplete=defaultdict(int)
    for i in range(minutes):
        item=samples.get(i,{})
        changes=item.get("changes")
        started=item.get("started",0)
        # 同一分钟多次切换按实际次数记录。用最早启动时刻判定分钟边界，防止下分钟重复计数。
        if started>0 and changes is not None:
            first=item.get("earliest",started) if changes else started
            if previous is not None and first!=previous:
                restarts+=1
            restarts+=int(changes)
            previous=started
        bad={k for k in required if k not in item or item.get(k+"_samples",0)<MIN_SAMPLES}
        if item.get("scrapes",0)<MIN_SAMPLES:bad.add("up")
        # 当前两种 JVM 分别使用 G1 和 Serial，均有三个堆分区。某分区整分钟消失时 min 无法识别。
        if target not in GATEWAYS and item.get("regions",0)<3:bad.add("heap")
        if changes or (started>0 and item.get("earliest",started)!=started):
            mixed+=1
        elif item.get("up")==0:
            down+=1
        elif item.get("up")!=1 or started<=0 or changes is None or "earliest" not in item or not required<=item.keys():
            missing+=1
        elif bad:
            sparse+=1
            for field in bad:incomplete[field]+=1
        else:
            if group and started!=group[-1]["started"]:
                segments.append(segment(group))
                group=[]
            group.append({k:item[k] for k in required})
            continue
        # 不跨缺口、离线和混合分钟比较极值。尾部缺测时连续时长必须归零。
        if group:
            segments.append(segment(group))
            group=[]
    continuous=len(group)
    if group:segments.append(segment(group))
    gaps=missing+sparse
    observed=minutes-gaps-down-mixed
    complete=observed==minutes
    return dict(gaps=gaps,missing=missing,sparse=sparse,incomplete=dict(incomplete),down=down,mixed=mixed,
                observed=observed,segments=len(segments),restarts=restarts,continuous=continuous,
                latest=segments[-1] if segments else None,
                alerts=sorted({a for s in segments for a in s["alerts"]}),complete=complete,
                stable=complete and len(segments)==1 and not restarts and not segments[0]["alerts"])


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
