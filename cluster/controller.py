"""开发集群协调器。固定管理单个命名空间内的专用资源，默认只读。"""
import datetime, hashlib, json, os, pathlib, subprocess, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

ROOT=pathlib.Path(__file__).resolve().parents[1]
NS="nexus-lab"
NAME="nexus-chat"
KIND="inferenceservices.infra.nexus.ai"
BASE=["kubectl","--context","docker-desktop","-n",NS,"--request-timeout=8s"]
IMAGE="ghcr.io/berriai/litellm@sha256:229665e372493ab0948f36ca813a5a20f352e258424383d6a7043bf088eb12fb"

def k(*args,data=None):
    return subprocess.check_output(BASE+list(args),input=None if data is None else json.dumps(data).encode(),timeout=15)

def get(kind,name):
    data=k("get",kind,name,"--ignore-not-found","-o","json")
    return json.loads(data) if data else {}

def patch(**changes):
    current=get(KIND,NAME)
    return json.loads(k("patch",KIND,NAME,"--type=merge","-p",json.dumps({
        "metadata":{"resourceVersion":current["metadata"]["resourceVersion"]},"spec":changes}),"-o","json"))

def inventory():
    nodes=json.loads(k("get","nodes","-o","json"))["items"]
    pods=json.loads(k("get","pods","-l","app="+NAME,"-o","json"))["items"]
    pool=[]
    for node in nodes:
        st=node["status"]
        labels=node["metadata"].get("labels",{})
        ready=not node.get("spec",{}).get("unschedulable") and any(
           c["type"]=="Ready" and c["status"]=="True" for c in st.get("conditions",[]))
        pool.append(dict(node=node["metadata"]["name"],ready=ready,zone=labels.get("topology.kubernetes.io/zone"),
            gpu=int(st["allocatable"].get("nvidia.com/gpu",0)),arch=st["nodeInfo"]["architecture"]))
    return pool,pods

def desired(spec,active,current,last,now):
    # 指标断采时不缩容。最小副本调整优先于冷却时间。
    minimum,maximum,target=spec["min"],spec["max"],spec["target"]
    if (any(type(n) is not int for n in (minimum,maximum,target,current)) or
        not 1<=minimum<=maximum<=3 or not 1<=target<=100 or current<0):
        raise ValueError("副本或并发目标超出实验集群契约")
    if not minimum<=current<=maximum:return min(max(current,minimum),maximum)
    if type(active) is not int or active<0:return current
    want=min(maximum,max(minimum,(active+target-1)//target))
    if want<current and (active or now-last<45):return current
    if want>current and now-last<5:return current
    return want

def sample(pod):
    if pod["metadata"].get("deletionTimestamp") or not pod["status"].get("podIP"):return None
    try:
        # 通过 apiserver 访问本命名空间内的模拟引擎，避免暴露节点端口。
        path=f'/api/v1/namespaces/{NS}/pods/{quote(pod["metadata"]["name"])}:19103/proxy/'
        value=json.loads(k("get","--raw",path))["active"]
        return value if type(value) is int and value>=0 else None
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
        return None

def total_active(values,current):
    # 部分副本尚未出现或超时，不能把其余空闲副本当作全组空闲。
    if not values or len(values)<current or any(type(n) is not int or n<0 for n in values):
        return None
    return sum(values)

def resources(cr,count):
    spec=cr["spec"]
    meta=cr["metadata"]
    owner=dict(apiVersion=cr["apiVersion"],kind=cr["kind"],name=NAME,uid=meta["uid"],controller=True)
    labels={"app":NAME}
    def resource(version,kind,name,**extra):
        return dict(apiVersion=version,kind=kind,metadata=dict(name=name,namespace=NS,
            labels=labels,ownerReferences=[owner]),**extra)
    text=(ROOT/"runtime/mock.py").read_text()
    digest=hashlib.sha256(text.encode()).hexdigest()
    config="runtime-"+digest[:12]
    cm=resource("v1","ConfigMap",config,data={"mock.py":text},immutable=True)
    svc=resource("v1","Service",NAME,spec=dict(selector=labels,ports=[dict(port=8000,targetPort=19103)]))
    # 错误版本专用于就绪探针失败演练。旧版本在新副本 Ready 前保持服务。
    port=19104 if spec["revision"]=="fault-probe" else 19103
    container=dict(name="engine",image=IMAGE,imagePullPolicy="IfNotPresent",
        command=["python3","/app-src/mock.py"],env=[dict(name="MOCK_BIND",value="0.0.0.0")],
        volumeMounts=[dict(name="source",mountPath="/app-src",readOnly=True)],
        resources=dict(requests=dict(cpu="25m",memory="32Mi"),limits=dict(cpu="250m",memory="96Mi")),
        securityContext=dict(allowPrivilegeEscalation=False,readOnlyRootFilesystem=True,
            capabilities={"drop":["ALL"]},runAsNonRoot=True,runAsUser=10001),
        startupProbe=dict(httpGet=dict(path="/",port=19103),periodSeconds=2,failureThreshold=20),
        readinessProbe=dict(httpGet=dict(path="/",port=port),periodSeconds=2,failureThreshold=2),
        lifecycle=dict(preStop={"exec":{"command":["python3","-c","import time; time.sleep(32)"]}}))
    template=dict(metadata=dict(labels=labels,annotations={"infra.nexus.ai/revision":spec["revision"],
        "infra.nexus.ai/digest":digest}),spec=dict(containers=[container],terminationGracePeriodSeconds=40,
        automountServiceAccountToken=False,securityContext=dict(seccompProfile=dict(type="RuntimeDefault")),
        volumes=[dict(name="source",configMap=dict(name=config))]))
    deploy=resource("apps/v1","Deployment",NAME,spec=dict(replicas=count,selector=dict(matchLabels=labels),
        strategy=dict(type="RollingUpdate",rollingUpdate=dict(maxUnavailable=0,maxSurge=1)),
        revisionHistoryLimit=3,minReadySeconds=1,template=template))
    return (cm,svc,deploy),digest

def apply(cr,res):
    meta=res["metadata"]
    prev=get(res["kind"],meta["name"])
    if prev:
        owners=prev["metadata"].get("ownerReferences",[])
        if not any(o.get("uid")==cr["metadata"]["uid"] and o.get("controller") for o in owners):
            raise RuntimeError("目标已由其他控制器管理")
        meta["resourceVersion"]=prev["metadata"]["resourceVersion"]
    # 在每个写入点重新检查资源代次与写入权。
    latest=get(KIND,NAME)
    if latest["metadata"]["uid"]!=cr["metadata"]["uid"] or latest["metadata"]["generation"]!=cr["metadata"]["generation"] or latest["spec"]["owner"]!="operator":
        raise RuntimeError("意图已变更，等待下一轮协调")
    k("apply","--server-side","--field-manager=nexus-lab","-f","-",data=res)

def reconcile():
    cr=get(KIND,NAME)
    m=cr["metadata"];spec=cr["spec"];old=cr.get("status",{})
    nodes,pods=inventory()
    dep=get("deployment",NAME)
    current=dep.get("spec",{}).get("replicas",0)
    ready=dep.get("status",{}).get("readyReplicas",0)
    now=int(time.time())
    last=old.get("lastScale",0)
    with ThreadPoolExecutor(max_workers=4) as workers:
        values=list(workers.map(sample,[p for p in pods if not p["metadata"].get("deletionTimestamp")]))
    active=total_active(values,current)
    target=desired(spec,active,current,last,now)
    objs,digest=resources(cr,target)
    phase=spec["owner"].upper()
    if spec["owner"]=="operator":
        if spec["engine"]!="mock" or spec["gpu"]!=0:
            phase="GPU_UNAVAILABLE"
        elif not any(n["ready"] for n in nodes):
            phase="NO_NODE"
        else:
            # Deployment 持有唯一副本写入权，交由 K8s 原生调度器分配节点。
            for obj in objs:apply(cr,obj)
            if target!=current:last=now
            dep=get("deployment",NAME)
            state=dep.get("status",{})
            ready=state.get("readyReplicas",0)
            # availableReplicas 可能全部来自旧版。只有目标版本的可用副本足够，才结束预热。
            matching=sum(1 for pod in pods if not pod["metadata"].get("deletionTimestamp")
                and pod["metadata"].get("annotations",{}).get("infra.nexus.ai/revision")==spec["revision"]
                and pod["metadata"].get("annotations",{}).get("infra.nexus.ai/digest")==digest
                and any(c["type"]=="Ready" and c["status"]=="True" for c in pod["status"].get("conditions",[])))
            phase="READY" if (matching>=target and state.get("observedGeneration")==dep["metadata"]["generation"]
                and state.get("updatedReplicas")==target and state.get("availableReplicas",0)>=target) else "WARMING"
        status=dict(phase=phase,observedGeneration=m["generation"],lastScale=last,ready=ready,desired=target,digest=digest)
        if status!=old:
            k("patch",KIND,NAME,"--subresource=status","--type=merge","-p",json.dumps({
              "metadata":{"resourceVersion":m["resourceVersion"]},"status":status}))
    summary=dict(nodes=nodes,context="docker-desktop",namespace=NS,phase=phase,revision=spec["revision"],
        active=active,ready=ready,target=target,generation=m["generation"],digest=digest,at=now)
    path=ROOT/".local"/"cluster.json"
    path.parent.mkdir(exist_ok=True)
    tmp=path.with_suffix("."+str(os.getpid())+".tmp")
    tmp.write_text(json.dumps(summary));tmp.replace(path)
    return summary

if __name__=="__main__":
    import sys
    if "--watch" not in sys.argv:
        print(json.dumps(reconcile()))
    else:
        while True:
            try:reconcile()
            except Exception as exc:print(type(exc).__name__,str(exc)[:180],flush=True)
            time.sleep(5)
