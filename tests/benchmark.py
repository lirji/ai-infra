"""短基线，仅比较本地模拟渠道。样本原始耗时保留在本地。"""
from check import *
import statistics,math
from pathlib import Path
count=int(os.getenv("BENCH_N","12"))
def one(target):
    start=time.perf_counter()
    response=call(target,dict(model="nexus-chat",stream=True,messages=[dict(role="user",content="你好")]),headers if target.startswith(gateway) else {},raw=True)
    line=response.readline()
    first=time.perf_counter()
    assert b"data: " in line and b"[DONE]" in response.read()
    return [round((first-start)*1000,2),round((time.perf_counter()-start)*1000,2)]
assert manage()["history"][0]["provider"]=="mock"
item=key()
headers={"Authorization":"Bearer "+item["secret"]}
results=[]
try:
    for parallel in (1,4):
        for root in ("http://127.0.0.1:19103/v1/",gateway):
            target=root+"chat/completions"
            one(target)
            with concurrent.futures.ThreadPoolExecutor(parallel) as pool:
                start=time.perf_counter()
                times=list(pool.map(one,[target]*count))
                elapsed=time.perf_counter()-start
            row=dict(source=root,concurrency=parallel,samples=count,rps=round(count/elapsed,2),median_first=statistics.median(a[0] for a in times),median_total=statistics.median(a[1] for a in times),p95=sorted(a[1] for a in times)[math.ceil(.95*count)-1])
            print(row)
            results.append(dict(row,raw=times))
    Path(".local/bench.json").write_text(json.dumps(results,indent=2))
finally:
    manage("/keys/"+item["id"]+"/revoke",{})
