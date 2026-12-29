"""仅供离线双代理试验。读取固定端口的累计指标，按负载阶段输出计数与时间差。"""
from collections import Counter
import csv
import http.client
import json
import math
import time
import uuid


# 白名单输出，不保留 URL、错误文本或原始指标标签。各 JVM 的 CPU、编译和 GC 时间可重叠。
SCALARS={
    "process_start_time_seconds":("jvm_start",1),
    "process_cpu_time_ns_total":("cpu_ms",1e-6),
    "jvm_compilation_time_ms_total":("jit_ms",1),
    "jvm_gc_pause_seconds_sum":("gc_ms",1000),
    "jvm_gc_pause_seconds_count":("gc_count",1),
    "jvm_gc_memory_allocated_bytes_total":("allocated_mib",1/(1024*1024)),
    "nexus_admin_read_rejected_total":("read_rejected",1),
    "nexus_dashboard_coalesced_total":("merged_reports",1),
    "nexus_session_coalesced_total":("merged_sessions",1),
    "nexus_identity_queue_timeouts_total":("queue_timeouts",1),
    "nexus_identity_rejected_total":("identity_rejected",1),
    "hikaricp_connections_timeout_total":("pool_timeouts",1)
}
TIMERS={
    "hikaricp_connections_acquire_seconds":"pool_wait",
    "hikaricp_connections_usage_seconds":"pool_hold",
    "nexus_admin_read_wait_seconds":"read_wait",
    "nexus_maintenance_delay_seconds":"scheduler_delay",
    "reactor_netty_connection_provider_pending_connections_time_seconds":"identity_queue",
    "nexus_identity_verification_seconds":"verification",
    "spring_cloud_gateway_requests_seconds":"forward"
}
PORTS=(19134,19135,19100)


def parse(raw):
    result=Counter()
    for line in raw.splitlines():
        if not line or line.startswith("#"):continue
        labels,_,value=line.rpartition(" ")
        name=labels.partition("{")[0]
        if name in SCALARS:
            key,scale=SCALARS[name]
        else:
            prefix,_,kind=name.rpartition("_")
            if kind not in ("sum","count"):continue
            group=TIMERS.get(prefix)
            if group=="identity_queue" and 'name="identity"' not in labels:continue
            if prefix=="http_server_requests_seconds":
                if 'uri="/admin/v1/identity"' in labels:group="identity"
                elif 'uri="/admin/v1/projects/' in labels:group="reports"
            if not group:continue
            key,scale=(group+"_ms",1000) if kind=="sum" else (group+"_count",1)
        reading=float(value)
        if not math.isfinite(reading) or reading<0:raise ValueError("诊断计数异常")
        result[key]+=reading*scale
        if key.startswith("identity_queue_") and 'status="ERROR"' in labels:
            # 连接池恢复时可能另有成功等待，保留总量并单独核对失败计时。
            result[key.replace("queue_", "queue_error_")]+=reading*scale
        if key in ("reports_count","identity_count"):
            # 不输出 URI、身份或异常正文，保留限流与服务失败的阶段差异。
            if 'status="429"' in labels:result[key[:-6]+"_limited"]+=reading
            if 'status="5' in labels:result[key[:-6]+"_errors"]+=reading
    if not {"cpu_ms","jit_ms","jvm_start"}<=result.keys():
        raise ValueError("诊断缺少 JVM 计数")
    return result


PROXY_COUNTERS=("stot","econ","eresp","hrsp_5xx","chkdown","wretr","cli_abrt","srv_abrt")
PROXY_MAXIMA=("qmax","smax","qtime_max","ctime_max","rtime_max","ttime_max")
PROXIES=(19138,19139)


def proxy_metrics(raw):
    """只保留读取队列 BACKEND 数值，不汇总服务器行，避免重复计数。"""
    rows=[row for row in csv.DictReader(raw.removeprefix("# ").splitlines())
          if row.get("pxname")=="console_reads" and row.get("svname")=="BACKEND"]
    if len(rows)!=1:raise ValueError("代理读队列缺失或重复")
    data={}
    for name in PROXY_COUNTERS+PROXY_MAXIMA:
        token=rows[0].get(name)
        if not token or not token.isascii() or not token.isdigit():raise ValueError("代理计数无效")
        data[name]=int(token)
    return data


def proxy_delta(before,after):
    """峰值从本轮启动累计，不把峰值差误认作本阶段峰值。"""
    if any(after[k]<before[k] for k in before):raise RuntimeError("代理计数回退")
    return dict(increments={k:after[k]-before[k] for k in PROXY_COUNTERS},
                since_start={k:after[k] for k in PROXY_MAXIMA})


def snapshot():
    result={}
    for port in PORTS+PROXIES:
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
        try:
            conn.request("GET","/pool;csv" if port in PROXIES else "/actuator/prometheus")
            with conn.getresponse() as response:
                if response.status!=200:raise RuntimeError("无法读取隔离实例指标")
                body=response.read(1024*1024+1)
                if len(body)>1024*1024:raise RuntimeError("隔离实例指标超过上限")
                result[port]=(proxy_metrics if port in PROXIES else parse)(body.decode())
        finally:
            conn.close()
    return result


def delta(before,after):
    """同一端口跨重启或丢失指标不能当作负耗时或零工作量。定时器按本段调用数加权。"""
    if before['jvm_start']!=after.get('jvm_start'):raise RuntimeError('隔离 JVM 已重启')
    if any(k not in after or after[k]<v for k,v in before.items()):
        raise RuntimeError("指标回退或缺失，请检查隔离实例是否重启")
    diff={key:value-before.get(key,0) for key,value in after.items() if key!="jvm_start"}
    for name in (*TIMERS.values(),"identity","reports"):
        n=diff.get(name+"_count")
        ms=diff.pop(name+"_ms",None)
        if (n is None)!=(ms is None):raise RuntimeError("计数与累计耗时不匹配")
        if n:diff[name+"_avg_ms"]=ms/n
        if name=="identity_queue" and n:
            ok=n-diff.get("identity_queue_error_count",0)
            elapsed=ms-diff.get("identity_queue_error_ms",0)
            if ok<0 or elapsed < -0.001:raise RuntimeError("排队失败计数超过总量")
            if ok:diff["identity_queue_success_avg_ms"]=max(0,elapsed)/ok
    return {key:round(value,2) for key,value in sorted(diff.items())}


class PhaseMetrics:
    """在一轮请求完整校验后采集，不把查询监控本身算入请求计时。"""
    def __init__(self,each=False,profile="default",connections=32):
        self.each=each
        self.previous=snapshot()
        self.start=time.monotonic()
        self.context=dict(runId=uuid.uuid4().hex,profile=profile,connections=connections,
                          roles={port:("edge" if port==19100 else "proxy" if port in PROXIES else "control")
                                 for port in PORTS+PROXIES})

    def __call__(self,n,index,rounds):
        if not self.each and index!=rounds and (n!=500 or index%4):return
        current=snapshot()
        values={port:delta(self.previous[port],current[port]) for port in PORTS}
        values.update({port:proxy_delta(self.previous[port],current[port]) for port in PROXIES})
        now=time.monotonic()
        if self.each:
            values["context"]=dict(self.context,level=n,round=index,intervalMs=round(1000*(now-self.start),2))
        self.start=now
        print("phase",n,index,json.dumps(values,separators=(",",":")),flush=True)
        self.previous=current
