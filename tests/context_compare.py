"""单独领取短时密钥，用真实调用账本核对压缩损益。"""
from live import api,wait
import subprocess,json,os
from pathlib import Path
if __name__=="__main__":
    assert api()["live"] and not any(k["active"] for k in api()["keys"])
    item=api("/keys",dict(label="上下文质量对照",hours=1))
    try:
        wait(lambda:api()["policy"]["ack"]==api()["policy"]["version"])
        d=json.loads(subprocess.check_output(["node","--experimental-strip-types","context-check.mjs"],cwd="nexus-console",
          env=dict(PATH=os.environ["PATH"],TEST_KEY=item["secret"]),timeout=400))
        wait(lambda:api("?trace="+d["receipts"][-1])["usage"])
        ledger=[api("?trace="+i)["usage"][0] for i in d.pop("receipts")]
        assert len(ledger)==18 and all(r["outcome"]=="SUCCEEDED" and r["provider"]=="openai" and r["estimated_usd"]!=None for r in ledger)
        d["inputs"]=[sum(r["input_tokens"] for r in ledger[i::3]) for i in range(3)]
        d["costs"]=[round(sum(r["estimated_usd"] for r in ledger[i::3]),9) for i in range(3)]
        Path("docs/results/context-compare.json").write_text(json.dumps(d,ensure_ascii=False,indent=2)+"\n")
        print(d)
    finally:api("/keys/"+item["id"]+"/revoke",{})
