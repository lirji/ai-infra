"""发布时独立并行检查两个控制台和两个推理入口。只汇总计数与延迟，不写文件。"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import select
import sys
import time

from availability import AUTH_STOP, credential_name, probe, pulse_header


def percentile(values):
    remaining=math.ceil(.95*sum(values.values()))
    for ms in sorted(values):
        remaining-=values[ms]
        if remaining<=0:return ms
    return None


def measure(seconds,wait):
    if seconds<=0:raise ValueError("观察时长必须为正数")
    if Path(".local/budget/owner").read_text().strip()!="native":
        raise RuntimeError("只适用于原生主站")
    headers={True:pulse_header(19104),False:pulse_header(19204)}
    os.environ.pop(credential_name(),None)
    tasks={name+"_"+kind:(native,kind) for native,name in ((True,"native"),(False,"docker"))
           for kind in ("pulse","ready")}
    counts={k:Counter() for k in tasks}
    latency={k:Counter() for k in tasks}
    gaps=rounds=0
    # 仅保留最早的异常样本，便于按相对时刻与换版步骤对齐。长时间故障也不记录响应体。
    incidents=[]
    def incident(at,name,status,ms):
        if len(incidents)<16:
            incidents.append(dict(offset_ms=round((at-start)*1000),probe=name,status=status,ms=ms))
    start=last=time.monotonic()
    stop=None
    # 一轮最多四个请求。超时时计入真实采样间隙，认证拒绝、限流和预算改变后不再发起下一轮。
    with ThreadPoolExecutor(4) as pool:
        while True:
            now=time.monotonic()
            if rounds and now-start>=seconds:break
            if now-last>1.5:
                gaps+=1
                incident(last,"sampler","gap",round((now-last)*1000))
            last=now
            pending={k:pool.submit(probe,kind,headers[native] if kind=="pulse" else {},
                                   native=native,detail=True) for k,(native,kind) in tasks.items()}
            for name,future in pending.items():
                result=future.result()
                native,kind=tasks[name]
                status=result["status"]
                if status=="ok" and kind=="pulse" and result.get("billing") is not native:
                    status="owner_changed"
                if status in AUTH_STOP or status=="owner_changed":
                    stop=name+" "+status
                if status!="ok" or result["ms"]>1000:
                    incident(now,name,status if status!="ok" else "slow",result["ms"])
                counts[name][status]+=1
                if status=="ok":latency[name][result["ms"]]+=1
            rounds+=1
            if stop:break
            if rounds==1:
                print("双端采样已启动",file=sys.stderr,flush=True)
            if wait(max(0,min(start+seconds,now+1)-time.monotonic())):break
    duration=time.monotonic()-start
    if start+duration-last>1.5:
        gaps+=1
        incident(last,"sampler","gap",round((start+duration-last)*1000))
    return dict(ok=not stop and not gaps and all(v["ok"]==rounds for v in counts.values()),
                rounds=rounds,seconds=round(duration,2),gaps=gaps,stopped=stop,counts=counts,incidents=incidents,
                success_p95_ms={k:percentile(v) for k,v in latency.items()})


def performance(report):
    return (report["ok"] and report["rounds"]>=10 and report["gaps"]==0
            and set(report["success_p95_ms"])=={"native_ready","native_pulse","docker_ready","docker_pulse"}
            and all(type(v) is int and 0<=v<=1000 for v in report["success_p95_ms"].values()))


def pause(seconds):
    if sys.stdin.isatty():
        return bool(select.select([sys.stdin],[],[],seconds)[0])
    time.sleep(seconds)
    return False


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds",type=int,help="最长观察秒数，交互终端按回车提前收尾")
    parser.add_argument("--gate",action="store_true",help="换版前强制连续至少十轮且各入口 P95 不超过一秒")
    args=parser.parse_args()
    if args.gate and args.seconds<10:parser.error("联合检查至少需要十秒")
    try:
        result=measure(args.seconds,(lambda seconds:time.sleep(seconds)) if args.gate else pause)
        if args.gate:result["ok"]=performance(result)
    except (ValueError,RuntimeError,OSError) as exc:
        sys.exit("双端采样未能完成。请检查本机入口、时长和预算归属。错误类型 "+type(exc).__name__)
    print(json.dumps(result,ensure_ascii=False))
    sys.exit(0 if result["ok"] else 1)
