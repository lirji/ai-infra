"""单机模拟栈实测。只创建临时密钥，不调用付费模型。"""
from check import *
from fleet import metrics,calls
from recovery import process,ready
from pathlib import Path

def run():
    assert manage()["enabled"]=="mock" and manage()["history"][0]["provider"]=="mock"
    a=key()
    b=key()
    headers={"Authorization":"Bearer "+a["secret"],"X-Nexus-Route":"auto","X-Nexus-Cache":"semantic"}
    other={"Authorization":"Bearer "+b["secret"]}
    def chat(prompt,result,h=headers):
        payload=dict(model="nexus-chat",messages=[dict(role="user",content=prompt)])
        with call(gateway+"chat/completions",payload,h,raw=True) as res:
            assert res.headers["X-Nexus-Cache"]==result
            assert res.headers["X-Route-Reason"]=="fixed"
            if result=="hit":
                assert res.headers["X-Saved-Tokens"]=="14"
                assert json.load(res)["usage"]["total_tokens"]==0
    def submit(prompts,idem,status=202):
        return call(gateway+"batches",dict(prompts=prompts,max_tokens=32,auto=True,cache=True),
                    {**headers,"Idempotency-Key":idem},status)
    def load(j):
        return call(gateway+"batches/"+j["id"],headers=headers)
    def states(j):
        return [x["state"] for x in load(j)["items"]]
    old=manage("/fleet")["settings"]
    def policy(x):
        manage("/fleet",x,user="admin")
        wait(lambda:metrics(19102).get("nexus_policy")==str(manage()["policy"]["version"]))
    try:
        before=calls()
        chat("什么是语义缓存？","miss")
        chat("语义缓存是什么意思？","hit")
        chat("什么不是语义缓存？","miss")
        chat("什么是语义缓存？","miss",{**headers,**other})
        assert calls()==before+3
        policy(dict(old,strict=True,rpm=10000,tpm=1000000,parallel=2))
        try:
            start=manage("/fleet")["settings"]
            chat("语义缓存是什么","hit")
            end=manage("/fleet")["settings"]
            assert end["reservations"]==start["reservations"]+1 and end["tokens"]==start["tokens"]
        finally:
            policy(dict(old,generation=manage("/fleet")["settings"]["generation"]))
        print("FAQ hit, negative control, key isolation and strict RPM OK")
        idem=str(uuid.uuid4())
        values=["什么是异步推理","异步推理是啥","!429"]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            jobs=list(pool.map(lambda _:submit(values,idem),range(4)))
        j=jobs[0]
        assert all(x["id"]==j["id"] for x in jobs)
        submit(["changed"],idem,409)
        submit(["  "],str(uuid.uuid4()),400)
        submit(["x"]*17,str(uuid.uuid4()),400)
        call(gateway+"batches/"+j["id"],headers=other,status=404)
        wait(lambda:load(j)["done"])
        assert states(j)==["succeeded","succeeded","failed"]
        rows=load(j)["items"]
        assert rows[1]["cache"]=="hit" and rows[2]["attempts"]==1
        j=submit(["cancel"]*12,str(uuid.uuid4()))
        req=url.Request(gateway+"batches/"+j["id"],headers=headers,method="DELETE")
        with url.urlopen(req,timeout=5) as res:
            assert json.load(res)["items"][-1]["state"]=="cancelled"
        secret="fixture-"+str(uuid.uuid4())
        j=submit([secret,"!timeout","resume"],str(uuid.uuid4()))
        wait(lambda:states(j)==["succeeded","running","queued"])
        rid=load(j)["items"][1]["request_id"]
        assert uuid.UUID(rid).version==4
        # 确认网关已经写入出站日志，避免把领取与出站之间的短暂窗口误判成已推理。
        wait(lambda:Path(".local/events",rid+".started").exists())
        assert call(gateway+"batches",headers=other)["batches"]==[]
        call(gateway+"batches",headers={**headers,"X-Expected-Project":"1"},status=403)
        raw=Path(".local/events/batches.db").read_bytes()
        assert a["secret"].encode() not in raw and secret.encode() not in raw
        process("restart","gateway")
        wait(ready)
        wait(lambda:load(j)["done"])
        assert states(j)==["succeeded","unknown","succeeded"]
        assert all(x["attempts"]==1 for x in load(j)["items"])
        assert load(j)["items"][1]["request_id"]==rid
        with url.urlopen(url.Request(gateway+"batches",headers=headers,method="HEAD"),timeout=5) as res:
            assert res.status==200 and res.headers["Cache-Control"]=="no-store" and res.read()==b""
        history=call(gateway+"batches",headers=headers)["batches"]
        assert len(history)==3 and all(set(x)=={"id","created","total","finished","succeeded","unknown"} for x in history)
        row=next(x for x in history if x["id"]==j["id"])
        assert row["finished"]==3 and row["succeeded"]==2 and row["unknown"]==1
        wait(lambda:any(x["id"]==rid and x["outcome"]=="UNKNOWN" for x in manage("?trace="+rid)["usage"]))
        print("Scoped history and interrupted request matched to UNKNOWN ledger entry")
        print("Concurrent dedupe, cancellation, encrypted checkpoints and crash recovery OK")
    finally:
        for item in [a,b]:manage("/keys/"+item["id"]+"/revoke",{})
    wait(lambda:metrics(19102).get("nexus_policy")==str(manage()["policy"]["version"]))
    call(gateway+"batches/"+j["id"],headers=headers,status=401)
    call(gateway+"batches",headers=headers,status=401)

if __name__=="__main__":run()
