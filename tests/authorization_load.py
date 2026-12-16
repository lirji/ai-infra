"""隔离控制面上的持续并发，验证权限撤回后无残留，记录每分钟尾延迟。"""
import base64,os,time,json,math,concurrent.futures,collections,argparse
import threading,urllib.request
from budget import run
from check import call

def exercise(base):
    url=base+"/admin/v1"
    def auth(login,password):
        return {"Authorization":"Basic "+base64.b64encode((login+":"+password).encode()).decode(),"X-Nexus":"console"}
    admin=auth("admin",os.environ["ADMIN_PASSWORD"])
    team=auth("team",os.environ["TEAM_PASSWORD"])
    def change(version,action,**kwargs):
        return call(url+"/tenancy/load",dict(version=version,action=action,**kwargs),admin)
    p=call(url+"/tenancy",dict(code="load",title="负载",project="A",budget=1),admin)["project"]
    change(1,"ROLE",name="监控",role="C_READ",actions=["MONITOR"],hours=1)
    user=auth("reader",change(2,"CREATE",login="reader",role="C_READ",projects=[p])["password"])
    requests=[(team,"/projects/1",403),(team,"/projects/2/overview",200),(admin,"/tenancy/load",200),(team,"/tenancy",200)]
    stopped=threading.Event()
    def healthy():
        # 压测与工作区共享宿主资源，工作区降级时停止施压。
        snapshot={}
        for port in [19102,19109]:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics",timeout=2) as r:
                    snapshot[port]={k:float(v) for line in r.read().decode().splitlines()
                        if line.startswith(("nexus_workers_online ","nexus_policy ","nexus_pool_","nexus_heartbeat_","nexus_strategy_","nexus_snapshot_","nexus_batch_","nexus_pending "))
                        and len(line.split())==2 for k,v in [line.split()]}
            except OSError as err:
                snapshot[port]={"error":type(err).__name__}
        if any(m.get("nexus_policy",0)<=0 or m.get("nexus_workers_online",0)<2 for m in snapshot.values()):
            print(json.dumps(dict(at=time.strftime("%F %T"),gateways=snapshot,host_load=os.getloadavg())),flush=True)
            raise RuntimeError("网关降级，已保留两个入口的同时段指标")
    healthy()
    start=time.monotonic()
    print("started",time.strftime("%F %T"),"workers",args.workers,"target",args.rate,flush=True)
    # 在同一进程内升压、回落，避免用重启掩盖积压和连接泄漏。
    rates=[args.rate, min(500,args.rate*3),args.rate] if args.ramp else [args.rate]
    # 按完成时间聚合；逐分钟释放，全天只保留毫秒直方图。
    lock=threading.Lock()
    windows=collections.defaultdict(collections.Counter)
    alltimes=collections.Counter()
    def quantile(hist,q):
        rank=math.ceil(sum(hist.values())*q)
        for ms,count in sorted(hist.items()):
            rank-=count
            if rank<=0:return ms
        raise ValueError("无完成请求")
    def flush(final=False):
        with lock:
            cutoff=int((time.monotonic()-start)//60)
            ready=[(m,windows.pop(m)) for m in sorted(windows) if final or m<cutoff]
        for minute,items in ready:
            times=collections.Counter()
            counts=collections.Counter()
            for (ms,status),n in items.items():
                times[ms]+=n
                counts[status]+=n
            alltimes.update(times)
            total=sum(times.values())
            print(json.dumps(dict(minute=minute+1,count=total,failed=counts["failed"],limited=counts["limited"],
                p95=quantile(times,.95),p99=quantile(times,.99))),flush=True)
            if counts["failed"] or counts["limited"]>=total*.10:
                raise RuntimeError("错误或限流超过门槛，停止压测")
    def worker(i):
        n=0
        while not stopped.is_set() and time.monotonic()-start<args.seconds*len(rates):
            h,path,status=requests[(n+i)%len(requests)]
            if i<2:h,path,status=user,"/projects/"+str(p if n%2 else 1)+"/overview",200 if n%2 else 403
            before=time.monotonic()
            try:
                result=call(url+path,headers=h,status=status)
                if path=="/tenancy":assert [s["id"] for s in result["projects"]]==[2]
                ok="ok"
            except AssertionError as error:
                if not error.args or not isinstance(error.args[0],tuple):raise
                actual=error.args[0][1]
                if actual==429:ok="limited"
                elif actual>=500:ok="failed"
                else:raise
            except OSError:ok="failed"
            phase=int((before-start)//args.seconds)
            with lock:
                now=time.monotonic()
                windows[int((now-start)//60)][round((now-before)*1000),ok]+=1
            if ok=="limited":time.sleep(1)
            n+=1
            stopped.wait(max(0,args.workers/rates[min(phase,len(rates)-1)]-(time.monotonic()-before)))
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        jobs=[pool.submit(worker,i) for i in range(args.workers)]
        try:
            while any(not job.done() for job in jobs):
                for job in jobs:
                    if job.done():job.result()
                healthy()
                flush()
                stopped.wait(3)
            for job in jobs:job.result()
        finally:stopped.set()
    elapsed=time.monotonic()-start
    flush(True)
    change(3,"REMOVE",login="reader")
    call(url+"/projects/"+str(p)+"/overview",headers=user,status=403)
    total=sum(alltimes.values())
    print("requests",total,"p95",quantile(alltimes,.95),"p99",quantile(alltimes,.99))
    print("elapsed",round(elapsed,2),"workers",args.workers,"rps",round(total/elapsed,2),"errors",0)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--seconds",type=int,default=300)
    parser.add_argument("--workers",type=int,default=16)
    parser.add_argument("--rate",type=int,default=80)
    parser.add_argument("--ramp",action="store_true")
    args=parser.parse_args()
    if args.ramp and (args.seconds%60 or args.seconds>28800):parser.error("每段需整分钟且总时长不超过一天")
    assert 1<=args.rate<=500
    assert 1<=args.seconds<=86400 and 4<=args.workers<=64
    if os.getenv("NEXUS_TEST_PG_BIN"):
        from private_database import isolated
        isolated(exercise)
    else:run(exercise)
