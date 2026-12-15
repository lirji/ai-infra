"""只在自建单机实例演练控制面失联和本地事件恢复。"""
from check import *
import pathlib,subprocess

def process(action,name):
    subprocess.run(["python3","scripts/process.py",action,name],check=True)
def ready():
    try:
        return "nexus_policy 0\n" not in url.urlopen("http://127.0.0.1:19102/metrics",timeout=2).read().decode() and bool(manage())
    except Exception:
        return False
def observe(event):
    return [r for r in manage()["usage"] if r["id"]==event["id"]]
if __name__=="__main__":
    assert not os.environ.get("NEXUS_PROVIDER")
    item=key()
    route=manage()["history"][0]
    assert route["provider"]=="mock"
    try:
        process("stop","control")
        ask(item)
        time.sleep(16)
        ask(item,status=503)
        process("restart","gateway")
        for _ in range(60):
            try:
                url.urlopen("http://127.0.0.1:19102/metrics",timeout=1).close()
                break
            except OSError:time.sleep(.1)
        ask(item,status=503)
    finally:
        process("start","control")
    for _ in range(60):
        if ready():break
        time.sleep(1)
    wait(ready)
    wait(lambda:any(x["key_id"]==item["id"] for x in manage()["usage"]))
    print("T07 expired snapshot and restart OK")
    calls=call("http://127.0.0.1:19103")["calls"]
    record=dict(id=str(uuid.uuid4()),key=item["id"],project=2,revision=route["revision"],outcome="UNKNOWN",input=None,output=None,duration=0,first=None)
    path=pathlib.Path(".local/events",record["id"]+".started")
    try:
        process("stop","gateway")
        path.write_text(json.dumps(record))
    finally:
        process("start","gateway")
    wait(lambda:len(observe(record))==1)
    endpoint="http://127.0.0.1:19101/internal/v1/usage"
    headers={"X-Service":os.environ["CONTROL_SERVICE_TOKEN"]}
    call(endpoint,record,headers)
    call(endpoint,dict(record,outcome="FAILED"),headers,409)
    for cached in [-1, 11, 0.5, "1"]:
        call(endpoint,dict(record,input=10,output=1,cached=cached),headers,400)
    call(endpoint,dict(record,cached=0),headers,400)
    call(endpoint,dict(record,input=10,output=1,cached=5),headers,409)
    assert len(observe(record))==1 and observe(record)[0]["outcome"]=="UNKNOWN"
    assert call("http://127.0.0.1:19103")["calls"]==calls
    manage("/keys/"+item["id"]+"/revoke",{})
    print("T08 restart, duplicate delivery and conflict OK")
