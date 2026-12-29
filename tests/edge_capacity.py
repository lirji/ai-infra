"""真实管理入口阶梯。统一预连接、逐次鉴权、完整读取和负载结束后的恢复校验。"""
import argparse
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
import socket
import subprocess
import time
from urllib.parse import urlsplit

from capacity import BILLING, WORKSPACE, budget, check, login, metric, refresh, seed, setup, temporary_database
from pressure import burst, request


@contextmanager
def edge(control,*options,processes=None):
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port=s.getsockname()[1]
    with subprocess.Popen(["java","-Xmx192m","-XX:ActiveProcessorCount=2","-jar","edge/target/edge-1.0-SNAPSHOT.jar",
            f"--server.port={port}","--management.tracing.enabled=false",*options],
            env={"PATH":os.environ["PATH"],"NEXUS_CONTROL_PORT":str(urlsplit(control).port)},
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as app:
        try:
            for _ in range(240):
                if app.poll() is not None:raise RuntimeError("临时入口启动失败")
                try:
                    with socket.create_connection(("127.0.0.1",port),timeout=.4):
                        break
                except OSError:time.sleep(.15)
            else:raise TimeoutError("临时入口未就绪")
            if processes is not None:processes.append(app)
            yield f"http://127.0.0.1:{port}"
        finally:
            app.terminate()
            try:
                app.wait(timeout=20)
            except subprocess.TimeoutExpired:
                app.kill()
                raise


def verify(label,body,size):
    if label=="home":
        assert body["totals"]["requests"]==size and len(body["usage"])==5
    else:
        assert body["invoices"] and all(row["status"]=="MATCH" for row in body["invoices"])


def check_latency(values,round_number):
    """每轮独立判定，按原始毫秒计算，避免聚合或四舍五入掩盖超标。"""
    if len(values)!=500 or sorted(values)[474]>1500:
        raise AssertionError(f"500 并发第 {round_number} 轮未满足全成功且 P95 ≤ 1500 ms")


async def measure(host,n,headers,rounds,size,observe=None,check_slo=False,export=False):
    clients=[]
    h=urlsplit(host)
    assert h.hostname=="127.0.0.1" and h.scheme=="http"
    counts=Counter()
    try:
        for i in range(0,n,25):
            clients.extend(await asyncio.gather(*(asyncio.open_connection(h.hostname,h.port)
                                                   for _ in range(min(25,n-i)))))
        items=[(label,request(h.netloc,path,headers)) for label,path in (("home",WORKSPACE),("billing",BILLING))]
        packets=[items[int(i%5==0)] for i in range(n)]
        samples=[]
        for index in range(1,rounds+1):
            elapsed,batch=await asyncio.wait_for(burst(clients,packets),20)
            codes=Counter()
            values=[]
            for label,ms,(code,resp,body) in batch:
                codes[code]+=1
                if code==200:
                    verify(label,json.loads(body),size)
                    values.append(ms)
                elif code==429:
                    assert resp.get("retry-after","").isdigit()
            counts.update(codes)
            print("edge",n,dict(codes),"ok/s",round(len(values)/elapsed,1),
                  "ms",metric(values) if values else "-",flush=True)
            if check_slo and n==500:
                if export:
                    samples.append(dict(concurrency=n,elapsedMs=elapsed*1000,samplesMs=values,failures=n-len(values)))
                else:
                    check_latency(values,index)
            if observe is not None:
                print("round end",n,index,round(time.time(),3),flush=True)
                await asyncio.to_thread(observe,n,index,rounds)
        if samples:
            # 原始毫秒仅在显式导出时写出。先交付失败轮证据，再执行同一门禁。
            print("skill-samples",json.dumps(dict(rounds=samples,p95LimitMs=1500,minRounds=8,minRequests=500)),flush=True)
            for i,sample in enumerate(samples,1):
                check_latency(sample["samplesMs"],i)
    finally:
        for _,writer in clients:writer.close()
        await asyncio.gather(*(writer.wait_closed() for _,writer in clients),return_exceptions=True)
    return counts


def trial(portal,size,levels,rounds,*,diagnose=False,check_slo=False,export=False,profile="default",connections=32):
    headers=login(portal)
    def read_both():
        for label,path in (("home",WORKSPACE),("billing",BILLING)):
            verify(label,check.call(portal+path,headers=headers),size)
    for _ in range(5):read_both()
    observe=None
    if diagnose:
        from edge_metrics import PhaseMetrics
        observe=PhaseMetrics(each=True,profile=profile,connections=connections)
    counts=Counter()
    for n in levels:
        observed=asyncio.run(asyncio.wait_for(measure(portal,n,headers,rounds,size,observe,check_slo,export),30*rounds+20))
        counts.update(observed)
        read_both()
        assert observed[200]>0,observed
    # 并发的同租户不同身份仍逐次验证。换用另一个会话的 Cookie 不得复用最近许可。
    viewer=login(portal,"viewer")
    other=login(portal)
    wrong=dict(headers,Cookie=other["Cookie"])
    with ThreadPoolExecutor(8) as pool:
        calls=[pool.submit(check.call,portal+path,headers=who,status=status)
               for path in (WORKSPACE,BILLING)
               for who,status in ((headers,200),(viewer,403),(other,200),(wrong,401))]
        for call in calls:call.result()
    read_both()
    print("total",dict(counts),flush=True)
    assert counts=={200:sum(levels)*rounds},counts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--burst",action="store_true",help="运行 50、100、200 和 500 并发")
    parser.add_argument("--proxy",action="store_true",help="使用本机临时离线 Docker 双代理和双控制面")
    parser.add_argument("--rounds",type=int,choices=range(1,31))
    parser.add_argument("--diagnose",action="store_true",help="仅在隔离双代理中分段采集 JVM、身份和报表计数")
    parser.add_argument("--check-slo",action="store_true",help="双代理 500 并发每轮全成功且 P95 ≤ 1500 ms")
    parser.add_argument("--skill-samples",action="store_true",help="导出 500 并发原始延迟供容量技能复核")
    parser.add_argument("--c1-only",action="store_true",help="仅隔离双代理对照实验使用 C1 编译，禁止与默认样本混报")
    parser.add_argument("--identity-connections",type=int,choices=(16,24,32,40))
    args=parser.parse_args()
    if args.identity_connections and not (args.proxy or args.check_slo):
        parser.error("连接对照只允许隔离双代理")
    if args.c1_only and not (args.proxy or args.check_slo):
        parser.error("编译策略对照只允许隔离双代理")
    if args.skill_samples and not args.check_slo:
        parser.error("导出依赖 --check-slo")
    if args.check_slo:
        if args.diagnose or (args.rounds is not None and args.rounds<8):
            parser.error("正式延迟检查须至少八轮且关闭诊断")
        args.proxy=args.burst=True
        args.rounds=args.rounds or 8
    if args.diagnose and not args.proxy:
        parser.error("--diagnose 只能和 --proxy 一起使用")
    size=20000 if args.burst else 2000
    levels=(50,100,200,500) if args.burst else (20,50)
    rounds=args.rounds or (3 if args.burst else 1)
    if args.proxy:
        from edge_pod import run
        return run(size,levels,rounds,diagnose=args.diagnose,check_slo=args.check_slo,export=args.skill_samples,c1_only=args.c1_only,connections=args.identity_connections or 32)
    def experiment(base):
        with edge(base) as portal:
            trial(portal,size,levels,rounds)
    from pathlib import Path
    os.environ.setdefault("NEXUS_TEST_PG_BIN",str(Path(".local/private-pg/package/native/bin").resolve()))
    with temporary_database() as private:
        db=setup(private)
        seed(db,size,90)
        refresh(db)
        budget.run(experiment,private=private,heap_mib=256,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2",
                   "MANAGEMENT_TRACING_ENABLED":"false","NEXUS_WORKSPACE":"capacity"})


if __name__=="__main__":
    main()
