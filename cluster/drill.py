"""在专用测试服务中演练扩缩容、失败发布、旧回执和权属切换。"""
from controller import *
import urllib.request as http
import threading

def until(predicate,limit=60):
    end=time.monotonic()+limit
    while time.monotonic()<end:
        state=reconcile()
        if predicate(state):return state
        time.sleep(2)
    raise RuntimeError(str(state))

def post(text):
    req=http.Request('http://127.0.0.1:19110/v1/chat/completions',
        json.dumps(dict(model="mock-chat",messages=[dict(role="user",content=text)],stream=True)).encode(),
        {"Content-Type":"application/json"})
    with http.urlopen(req,timeout=25) as r:
        assert b"[DONE]" in r.read()

def run():
    old=get(KIND,NAME)
    spec=old["spec"]
    assert spec["engine"]=="mock" and spec["min"]==1 and spec["max"]>=2
    patch(owner="operator",target=2,revision="baseline")
    until(lambda s:s["phase"]=="READY")
    original=get("deployment",NAME)
    generation=original["metadata"]["generation"]
    reconcile()
    assert generation==get("deployment",NAME)["metadata"]["generation"]
    print("重复协调未产生新部署")
    proc=subprocess.Popen(BASE+["port-forward","svc/"+NAME,"19110:8000"],stdout=subprocess.PIPE)
    try:
        assert b"Forwarding" in proc.stdout.readline()
        post("hello")
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks=[pool.submit(post,"!slow") for _ in range(4)]
            print("负载扩容",until(lambda s:s["target"]==2,12))
            for task in tasks:task.result()
        print("四条在途流全部结束")
        until(lambda s:s["ready"]>=2)
        print("冷却后缩容",until(lambda s:s["target"]==1 and s["ready"]==1,75))
        patch(revision="fault-probe")
        reconcile()
        time.sleep(7)
        state=reconcile()
        assert state["phase"]=="WARMING" and state["ready"]>=1
        slices=json.loads(k("get","endpointslices","-l","kubernetes.io/service-name="+NAME,"-o","json"))["items"]
        assert any(endpoint.get("conditions",{}).get("ready") for group in slices for endpoint in group["endpoints"])
        print("故障版本未就绪，旧版本仍有可用端点")
        patch(revision="baseline")
        until(lambda s:s["phase"]=="READY")
        saved=get(KIND,NAME)
        (ROOT/".local"/"exported-intent.json").write_text(json.dumps(saved["spec"]))
        patch(owner="paused")
        stale=subprocess.run(BASE+["patch",KIND,NAME,"--subresource=status","--type=merge","-p",
            json.dumps(dict(metadata=dict(resourceVersion=saved["metadata"]["resourceVersion"]),status=dict(phase="STALE")))],capture_output=True)
        assert stale.returncode and b"Conflict" in stale.stderr
        assert reconcile()["phase"]=="PAUSED"
        obj=get("deployment",NAME)
        patch(owner="observe")
        assert reconcile()["phase"]=="OBSERVE"
        assert get("deployment",NAME)["metadata"]["generation"]==obj["metadata"]["generation"]
        print("过期状态被拒绝，暂停与只读期间无部署写入")
    finally:
        proc.terminate()
        proc.wait(timeout=8)
        patch(**dict(spec,owner="operator"))
        until(lambda s:s["phase"]=="READY")
        if spec["owner"]!="operator":
            patch(owner=spec["owner"])
            reconcile()
if __name__=="__main__":run()
