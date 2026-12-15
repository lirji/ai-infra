"""真实研发项目验收。两项批任务、多意图向量检索和一次内存命中。不改变发布版本。"""
import uuid,urllib.request,time,json
from check import call,manage,gateway,wait

def api(path="",body=None):
    return manage(path,body,p=1,user="admin")

def run():
    state=api()
    assert state["live"] and state["history"][0]["provider"]=="openai" and not state["history"][0]["baseline"]
    item=api("/keys",dict(label="真实推理路径验收",hours=1))
    try:
        wait(lambda:api()["policy"]["ack"]==api()["policy"]["version"])
        h={"Authorization":"Bearer "+item["secret"],"Content-Type":"application/json"}
        def query(prompt):
            req=urllib.request.Request(gateway+"chat/completions",json.dumps(dict(model="nexus-chat",max_tokens=1536,
                messages=[dict(role="user",content=prompt)])).encode(),{**h,"X-Nexus-Cache":"vector","X-Nexus-User":"cache-audit"})
            with urllib.request.urlopen(req,timeout=35) as res:
                choice=json.load(res)["choices"][0]
                assert choice["message"]["content"] and choice["finish_reason"]=="stop",choice["finish_reason"]
                return res.headers
        a=query("什么是质数？")
        assert int(a["X-Embedding-Tokens"])>0 and a["X-Nexus-Cache"]=="miss"
        b=query("质数是什么？")
        assert int(b["X-Embedding-Tokens"])>0 and b["X-Cache-Source"]=="pgvector"
        print("live embeddings",a["X-Embedding-Tokens"],b["X-Embedding-Tokens"],"second",b["X-Nexus-Cache"],b.get("X-Cache-Source"))
        assert query("什么是质数？")["X-Cache-Source"]=="memory"
        purpose=query("负载均衡有什么用途？")
        alias=query("负载均衡有什么用？")
        mechanism=query("负载均衡的原理是什么？")
        assert purpose["X-Vector-Task"]=="purpose" and float(alias["X-Vector-Threshold"])>=.95
        assert alias["X-Cache-Source"]=="pgvector"
        assert mechanism["X-Vector-Task"]=="mechanism" and float(mechanism["X-Vector-Threshold"])>=.844
        assert mechanism["X-Nexus-Cache"]=="miss"
        assert purpose["X-Client-Tag"]==alias["X-Client-Tag"] and len(alias["X-Client-Tag"])==20
        req=dict(prompts=["只输出整数：23 加 19 等于多少？","只输出英文大写字母 OK"],max_tokens=64)
        headers={**h,"Idempotency-Key":str(uuid.uuid4())}
        job=call(gateway+"batches",req,headers,202)["id"]
        assert call(gateway+"batches",req,headers,202)["id"]==job
        call(gateway+"batches",dict(req,max_tokens=63),headers,409)
        for _ in range(90):
            data=call(gateway+"batches/"+job,headers=h)
            if data["done"]:break
            time.sleep(1)
        assert all(i["state"]=="succeeded" and i["attempts"]==1 for i in data["items"])
        assert [i["text"].strip() for i in data["items"]]==["42","OK"]
        ids=[r["X-Request-Id"] for r in (a,purpose,mechanism)]+[i["request_id"] for i in data["items"]]
        assert not api("?trace="+b["X-Request-Id"])["usage"]
        ledger=api("/ledger?day="+api("/insights")["today"])
        assert not any(x["request_id"]==b["X-Request-Id"] for x in ledger)
        for rid in ids:
            wait(lambda:api("?trace="+rid)["usage"])
            row=api("?trace="+rid)["usage"][0]
            assert row["provider"]=="openai" and row["outcome"]=="SUCCEEDED" and row["estimated_usd"] is not None
        print("OpenAI batch, deduplication, accounting and vector check OK",len(ids),"generations")
    finally:
        api("/keys/"+item["id"]+"/revoke",{})
if __name__=="__main__":run()
