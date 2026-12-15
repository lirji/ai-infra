"""真实双网关与 PostgreSQL 竞争测试，只修改测试项目的临时策略。"""
from check import *
import subprocess,threading
from pathlib import Path

def metrics(port):
    try:
        return dict(line.split() for line in url.urlopen(f"http://127.0.0.1:{port}/metrics",timeout=1).read().decode().splitlines())
    except OSError:
        return {}

def status():
    return manage("/fleet")
def apply(settings):
    manage("/fleet",settings,user="admin")
    v=str(manage()["policy"]["version"])
    wait(lambda:all(metrics(port).get("nexus_policy")==v for port in [19102,19109]))
    return status()["settings"]
def process(action):
    subprocess.run(["python3","scripts/process.py",action,"mock3"],check=True)
def calls():
    return sum(call(f"http://127.0.0.1:{port}/")["calls"] for port in [19103,19107,19108])

def run():
    old=status()["settings"]
    assert not old["strict"] and manage()["history"][0]["provider"]=="mock"
    assert not metrics(19109)
    item=key()
    secondary=subprocess.Popen([".local/gateway"],env={"CONTROL_SERVICE_TOKEN":os.environ["CONTROL_SERVICE_TOKEN"],"NEXUS_SECONDARY":"1"},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        manage("/fleet",old,403)
        current=apply(dict(old,a=1,b=2,c=0))
        manage("/fleet",old,409,user="admin")
        picks=[ask(item,raw=True).headers["X-Replica"] for _ in range(9)]
        assert picks.count("1")==3 and picks.count("2")==6,picks
        current=apply(dict(current,a=1,b=1,c=1,strategy="least"))
        process("stop")
        wait(lambda:not status()["nodes"][2]["healthy"])
        assert all(ask(item,raw=True).headers["X-Replica"]!="3" for _ in range(6))
        process("start")
        wait(lambda:status()["nodes"][2]["healthy"])
        print("P10 1:2:0 distribution, drain, health removal and return OK")
        current=apply(dict(current,strict=True,parallel=1,rpm=10000,tpm=1000000))
        def race(port):
            barrier.wait()
            try:
                response=url.urlopen(url.Request(f"http://127.0.0.1:{port}/v1/chat/completions",json.dumps(dict(model="nexus-chat",messages=[dict(role="user",content="!slow")],stream=True)).encode(),{"Authorization":"Bearer "+item["secret"]}),timeout=5)
                response.readline()
                return response
            except urllib.error.HTTPError as err:
                assert err.status==429,(port,err.status)
                return None
        before=calls()
        barrier=threading.Barrier(2)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results=list(pool.map(race,[19102,19109]))
        assert sum(x!=None for x in results)==1 and calls()==before+1
        for result in results:
            if result:result.close()
        wait(lambda:status()["settings"]["unresolved"]>old["unresolved"])
        current=apply(dict(current,tpm=1))
        ask(item,status=429)
        current=apply(dict(current,tpm=1000000,rpm=1))
        ask(item,status=429)
        assert calls()==before+1
        print("P11 two gateways one outbound, unknown retained, RPM and TPM OK")
        manage("/lab",{})
        report=json.loads(status()["runs"][0]["payload"])
        assert report["dataset"]=="mock-skew-v2" and {r["strategy"] for r in report["results"]}=={"round","least","prefix","adaptive"} and all(r["ok"]==12 for r in report["results"])
        print("P13 persisted 48 measured requests OK")
    finally:
        process("start")
        try:
            manage("/fleet",dict(old,generation=status()["settings"]["generation"]),user="admin")
            manage("/keys/"+item["id"]+"/revoke",{})
        finally:
            secondary.terminate()
            secondary.wait(timeout=5)
if __name__=="__main__":run()
