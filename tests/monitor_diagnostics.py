"""仅采集固定回环试点的数值指标。不输出异常文本、URL、会话或任意标签。"""
from collections import Counter
import http.client
import math
import re

METRICS={"jvm_gc_pause_seconds_sum":"gc_us","hikaricp_connections_acquire_seconds_sum":"pool_us",
         "hikaricp_connections_timeout_total":"pool_timeout","jvm_threads_peak_threads":"peak_threads",
         "tomcat_threads_busy_threads":"busy_threads","hikaricp_connections_pending":"pool_pending",
         "process_cpu_time_ns_total":"cpu_ns","nexus_auth_failures_total":"auth_errors"}


def auth_counter(row):
    """仅保留受控阶段和原因，忽略其他标签以及未识别的序列。"""
    stage = re.search(r'(?:[{,])stage="(context|scope)"(?=[,}])', row)
    reason = re.search(r'(?:[{,])reason="(connection|timeout|response|dependency|capacity|interrupted)"(?=[,}])', row)
    if stage and reason:
        return stage[1] + "_" + reason[1]


def snapshot(api):
    port=re.fullmatch(r"http://127[.]0[.]0[.]1:([0-9]{1,5})/admin/v1",api)
    if not port:return {}
    conn=http.client.HTTPConnection("127.0.0.1",int(port[1]),timeout=1)
    try:
        conn.request("GET","/actuator/prometheus")
        response=conn.getresponse()
        if response.status!=200:return {}
        text=response.read(2097153)
        if len(text)>2097152:return {}
        counters=Counter()
        for row in text.decode().splitlines():
            name=METRICS.get(row.split("{",1)[0].split(" ",1)[0])
            if not name:continue
            n=float(row.rpartition(" ")[2])
            if math.isfinite(n) and n>=0:
                if name=="auth_errors" and (key:=auth_counter(row)):
                    counters[key]+=round(n)
                counters[name]+=round(n*(1000000 if name.endswith("_us") else 1))
        return dict(counters)
    except (OSError,ValueError,http.client.HTTPException,OverflowError):
        return {}
    finally:
        conn.close()


def failure(error,previous,current):
    kind="response"
    if isinstance(error,TimeoutError):kind="timeout"
    elif isinstance(error,OSError):kind="transport"
    elif isinstance(error,AssertionError):kind="assertion"
    data=dict(kind=kind)
    if isinstance(error,AssertionError) and error.args:
        item=error.args[0]
        if isinstance(item,tuple) and len(item)==3 and type(item[1]) is int and 100<=item[1]<=599:
            data.update(kind="http",status=item[1])
    # 累计计数只做相邻采样差值，瞬时读数直接保留。不能据此单独推断故障原因。
    for key,n in current.items():
        if key.startswith(("context_","scope_")):continue
        if key in ("peak_threads","busy_threads","pool_pending"):data[key]=n
        elif key in previous and n>=previous[key]:data[key]=n-previous[key]
    # Micrometer 在首次失败才注册对应时间序列，前次完整快照没有该序列等价于零。
    if previous and current:
        changes={key:n-previous.get(key,0) for key,n in current.items()
                 if key.startswith(("context_","scope_")) and n>previous.get(key,0)}
        if changes:data["auth_failures"]=changes
    return data
