"""仅在本机对临时 pause 工作负载做 KEDA 与 HPA 实际扩缩容演练。"""
import datetime as dt
import json
import secrets
import subprocess
import time

cmd=["kubectl","--context","docker-desktop","-n","nexus-runtime","--request-timeout=15s"]
name="scale-check-"+secrets.token_hex(5)
def run(*args,body=None):
    return subprocess.check_output(cmd+list(args),input=json.dumps(body) if body else None,text=True)
def create(kind,spec,version):
    run("create","-f","-",body=dict(apiVersion=version,kind=kind,metadata=dict(name=name),spec=spec))
def wait(count):
    for _ in range(60):
        d=json.loads(run("get","deployment",name,"-o","json"))
        if d["spec"]["replicas"]==d["status"].get("readyReplicas")==count:
            print("ready",count,flush=True)
            return
        time.sleep(2)
    raise RuntimeError("伸缩超时")
def schedule(offset):
    stamp=dt.datetime.now(dt.timezone.utc)+dt.timedelta(minutes=offset)
    return stamp.strftime("%M %H * * *")
def trigger(start,end):
    return dict(type="cron",metadata={"timezone":"UTC","start":schedule(start),"end":schedule(end),"desiredReplicas":"2"})

if __name__=="__main__":
    assert run("get","nodes","-o","name").strip()=="node/docker-desktop"
    labels=dict(app=name)
    container=dict(name="pause",image="registry.k8s.io/pause:3.10.2",imagePullPolicy="IfNotPresent",
        securityContext=dict(runAsUser=65535,allowPrivilegeEscalation=False,capabilities=dict(drop=["ALL"])))
    create("Deployment",dict(replicas=1,selector=dict(matchLabels=labels),
        template=dict(metadata=dict(labels=labels),spec=dict(automountServiceAccountToken=False,containers=[container]))),"apps/v1")
    try:
        wait(1)
        create("ScaledObject",dict(scaleTargetRef=dict(name=name),minReplicaCount=1,maxReplicaCount=2,
            advanced=dict(horizontalPodAutoscalerConfig=dict(behavior=dict(scaleDown=dict(stabilizationWindowSeconds=0)))),
            triggers=[trigger(-10,20)]),"keda.sh/v1alpha1")
        try:
            wait(2)
            run("patch","scaledobject",name,"--type=merge","-p",json.dumps({"spec":{"triggers":[trigger(30,60)]}}))
            wait(1)
        finally:
            run("delete","scaledobject",name,"--timeout=60s")
    finally:
        run("delete","deployment",name,"--timeout=60s")
