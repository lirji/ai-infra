"""实际进程、租约和向量索引验收。离线运行，不调用收费 API。"""
from check import *
from recovery import process
from fleet import calls
from pathlib import Path
import subprocess

def run():
    assert manage()["enabled"]=="mock" and manage()["history"][0]["provider"]=="mock"
    a=key()
    headers={"Authorization":"Bearer "+a["secret"]}
    def submit(text):
        return call(gateway+"batches",dict(prompts=[text],max_tokens=32),
            {**headers,"Idempotency-Key":str(uuid.uuid4())},202)["id"]
    def result(id):
        return call(gateway+"batches/"+id,headers=headers)["items"][0]
    def rpc(op,data,status=200):
        return call("http://127.0.0.1:19102/internal/batch/"+op,data,{"X-Worker":os.environ["NEXUS_WORKER_TOKEN"]},status)
    def vector(prompt):
        with call(gateway+"chat/completions",dict(model="nexus-chat",messages=[dict(role="user",content=prompt)]),{**headers,"X-Nexus-Cache":"vector"},raw=True) as r:
            return r.headers
    try:
        present=subprocess.check_output(["docker","compose","exec","-T","vectors","psql","-U","nexus","-d","nexus_vectors","-Atc","select count(*) from vector_policy"]).strip()
        assert vector("什么是连续批处理？")["X-Nexus-Cache"]=="miss"
        hit=vector("连续批处理是什么？")
        if present!=b"0":
            assert hit["X-Cache-Source"]=="pgvector" and float(hit["X-Vector-Similarity"])>=.75
            print("Calibrated pgvector hit",hit["X-Vector-Similarity"])
        else:assert hit["X-Cache-Source"]=="fallback"
        assert vector("什么是动态批处理？")["X-Nexus-Cache"]=="miss"
        assert vector("什么不是连续批处理？")["X-Nexus-Cache"]=="miss"
        call("http://127.0.0.1:19102/internal/batch/claim",dict(Node="bad"),status=403)
        # 无模型调用的领取阶段失联。分别检查续租、抢占、迟到的旧令牌。
        process("stop","worker1")
        process("stop","worker2")
        before=calls()
        job=submit("failover")
        old=rpc("claim",dict(Node="lost"))
        assert old["Batch"]==job and result(job)["state"]=="leased"
        rpc("renew",old)
        rpc("dispatch",dict(old,Node="other"),409)
        process("start","worker2")
        wait(lambda:result(job)["state"]=="succeeded")
        r=result(job)
        assert r["worker"]=="node-2" and r["attempts"]==1 and r["request_id"]!=old["ID"]
        rpc("dispatch",old,409)
        rpc("commit",old,409)
        assert calls()==before+1
        # 两个进程各自持有一个在途请求。杀掉已出站工作进程，禁止再次发起推理。
        first=submit("!timeout")
        wait(lambda:result(first)["state"]=="running")
        process("start","worker1")
        second=submit("takeover")
        wait(lambda:result(second)["state"]=="succeeded")
        assert result(second)["worker"]=="node-1"
        process("stop","worker2")
        wait(lambda:result(first)["state"]=="unknown")
        assert result(first)["attempts"]==1 and calls()==before+3
        print("Leases renewed; abandoned claim recovered once, stale completion rejected, dispatched work not retried")
    finally:
        for w in ["worker1","worker2"]:process("start",w)
        manage("/keys/"+a["id"]+"/revoke",{})
if __name__=="__main__":run()
