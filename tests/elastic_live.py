"""显式付费验证本机空闲的双进程工作区，24 个独立真实请求。"""
from live import api,call,wait
import time,uuid
from concurrent.futures import ThreadPoolExecutor

url="http://127.0.0.1:19120/v1/batches"
def workers():
    nodes=api("/ops/live")["nodes"]
    return max(n["workers"] for n in nodes if n["online"])

def run(size=24):
    if not 1<=size<=512:raise ValueError("批量超出本机限制")
    state=api()
    if not state["live"] or state["history"][0]["provider"]!="openai" or any(k["active"] for k in state["keys"]):
        raise RuntimeError("需要空闲的真实工作区")
    wait(lambda:workers()==2)
    keys=[]
    try:
        for _ in range((size+47)//48):keys.append(api("/keys",dict(label="执行槽弹性验收",hours=1)))
        wait(lambda:api()["policy"]["ack"]==api()["policy"]["version"])
        def send(i):
            h={"Authorization":"Bearer "+keys[i//48]["secret"]}
            payload=dict(priority=i%2,prompts=[f"编号 {i}。仅回复大写 OK。"],max_tokens=32)
            job=call(url,payload,{**h,"Idempotency-Key":str(uuid.uuid4())},202)
            assert job["priority"]==i%2
            return job["id"],h
        def read(job):return call(url+"/"+job[0],headers=job[1])
        peak=2
        with ThreadPoolExecutor(6) as pool:
            jobs=list(pool.map(send,range(size)))
            rows=[]
            for _ in range(100+size*2):
                peak=max(peak,workers())
                sample=list(pool.map(read,jobs))
                rows.extend(r for r in sample if r["done"])
                jobs=[j for j,r in zip(jobs,sample) if not r["done"]]
                if not jobs:break
                time.sleep(.6)
        items=[r["items"][0] for r in rows]
        print("slots",peak,"success",sum(t["state"]=="succeeded" for t in items),flush=True)
        assert all(t["state"]=="succeeded" and t["attempts"]==1 for t in items)
        assert len({t["request_id"] for t in items})==size and 2<peak<=6
        for _ in range(40):
            if workers()==2:break
            time.sleep(.5)
        assert workers()==2
        print(size,"unique completions, slots returned to 2")
    finally:
        for item in keys:api("/keys/"+item["id"]+"/revoke",{})
if __name__=="__main__":
    import sys
    run(int(sys.argv[1]) if len(sys.argv)==2 else 24)
