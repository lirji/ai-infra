"""OpenAI 小规模混合负载。每档同时提交两个批次和一组交互调用，失败不重发。"""
from live import api,call,gateway,wait
from concurrent.futures import ThreadPoolExecutor
from time import monotonic,sleep
import json,urllib.request,uuid,math

def run():
    state=api()
    assert state["live"] and state["history"][0]["provider"]=="openai" and not state["history"][0]["baseline"]
    item=api("/keys",dict(label="OpenAI 混合负载",hours=1))
    h={"Authorization":"Bearer "+item["secret"],"Content-Type":"application/json"}
    text="Return only OK."
    def one(batch):
        start=monotonic()
        if batch:
            job=call(gateway+"batches",dict(prompts=[text],max_tokens=16),{**h,"Idempotency-Key":str(uuid.uuid4())},202)
            while not job["done"]:
                if monotonic()-start>60:raise TimeoutError("检查批次，禁止盲目重发")
                sleep(.25)
                job=call(gateway+"batches/"+job["id"],headers=h)
            row=job["items"][0]
            assert row["state"]=="succeeded" and row["attempts"]==1 and row["text"].strip()
            exact=row["text"].strip()=="OK"
        else:
            req=urllib.request.Request(gateway+"chat/completions",json.dumps(dict(model="nexus-chat",max_tokens=16,messages=[dict(role="user",content=text)])).encode(),h)
            with urllib.request.urlopen(req,timeout=35) as res:
                text_out=json.load(res)["choices"][0]["message"]["content"].strip()
                assert text_out
                exact=text_out=="OK"
        return round((monotonic()-start)*1000),exact
    try:
        wait(lambda:api()["policy"]["ack"]>=item["version"])
        for n in (1,4,6):
            start=monotonic()
            with ThreadPoolExecutor(n+2) as pool:
                results=list(pool.map(one,[True,True]+[False]*n))
            times=[x[0] for x in results]
            print("exact",sum(x[1] for x in results),"of",len(results),"interactive",n,"p95_ms",sorted(times[2:])[math.ceil(.95*n)-1],"batch_ms",times[:2],"rps",round((n+2)/(monotonic()-start),2),flush=True)
    finally:
        api("/keys/"+item["id"]+"/revoke",{})
if __name__=="__main__":run()
