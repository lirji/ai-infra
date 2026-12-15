"""显式付费验证本机空闲的双进程工作区，24 个独立真实请求。"""
from live import api,call,wait
import time,uuid
from concurrent.futures import ThreadPoolExecutor

url="http://127.0.0.1:19120/v1/batches"
def workers():
    nodes=api("/ops/live")["nodes"]
    return max(n["workers"] for n in nodes if n["online"])

def run():
    state=api()
    if not state["live"] or state["history"][0]["provider"]!="openai" or any(k["active"] for k in state["keys"]):
        raise RuntimeError("需要空闲的真实工作区")
    wait(lambda:workers()==2)
    item=api("/keys",dict(label="执行槽弹性验收",hours=1))
    try:
        wait(lambda:api()["policy"]["ack"]==api()["policy"]["version"])
        h={"Authorization":"Bearer "+item["secret"]}
        def send(i):
            payload=dict(priority=i%2,prompts=[f"编号 {i}。仅回复大写 OK。"],max_tokens=32)
            job=call(url,payload,{**h,"Idempotency-Key":str(uuid.uuid4())},202)
            assert job["priority"]==i%2
            return job["id"]
        def read(key):return call(url+"/"+key,headers=h)
        peak=2
        with ThreadPoolExecutor(6) as pool:
            jobs=list(pool.map(send,range(24)))
            for _ in range(100):
                peak=max(peak,workers())
                rows=list(pool.map(read,jobs))
                if all(r["done"] for r in rows):break
                time.sleep(.6)
        items=[r["items"][0] for r in rows]
        print("slots",peak,"success",sum(t["state"]=="succeeded" for t in items),flush=True)
        assert all(t["state"]=="succeeded" and t["attempts"]==1 for t in items)
        assert len({t["request_id"] for t in items})==24 and 2<peak<=6
        for _ in range(40):
            if workers()==2:break
            time.sleep(.5)
        assert workers()==2
        print("24 unique completions, slots returned to 2")
    finally:
        api("/keys/"+item["id"]+"/revoke",{})
if __name__=="__main__":run()
