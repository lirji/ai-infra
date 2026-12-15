"""生成跨主机工作池清单，按项目自有协调器积压信号调整副本。默认只读。"""
import argparse,json,os,re,subprocess,time,urllib.request,urllib.parse,math

class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None

def target(queue,replicas,idle):
    if type(queue)!=int or queue<0 or not 1<=replicas<=12:raise ValueError("无效工作池观测")
    if queue>0:return max(replicas,min(12,math.ceil(queue/6)))
    return max(1,replicas-1) if idle>=6 else replicas

def manifest(image,endpoint):
    url=urllib.parse.urlsplit(endpoint)
    if (url.scheme!="https" or not url.hostname or url.path or url.username or url.query or url.fragment
        or not re.fullmatch("[a-z0-9./:_-]+@sha256:[a-f0-9]{64}",image)):raise ValueError("需要受信 HTTPS 协调器和不可变镜像")
    labels={"app":"nexus-worker"}
    env=[dict(name="NODE",valueFrom=dict(fieldRef=dict(fieldPath="metadata.uid"))),
         dict(name="NEXUS_WORKER_TOKEN",valueFrom=dict(secretKeyRef=dict(name="nexus-worker",key="token"))),
         dict(name="NEXUS_COORDINATOR",value=endpoint)]
    spec=dict(automountServiceAccountToken=False,terminationGracePeriodSeconds=55,
        topologySpreadConstraints=[dict(maxSkew=1,topologyKey="kubernetes.io/hostname",whenUnsatisfiable="DoNotSchedule",labelSelector=dict(matchLabels=labels))],
        containers=[dict(name="worker",image=image,args=["worker","$(NODE)"],env=env,
        resources=dict(requests={"cpu":"100m","memory":"64Mi"},limits={"cpu":"1","memory":"256Mi"}),
        securityContext=dict(runAsNonRoot=True,readOnlyRootFilesystem=True,allowPrivilegeEscalation=False,capabilities=dict(drop=["ALL"])))])
    return dict(apiVersion="apps/v1",kind="Deployment",metadata=dict(name="nexus-worker",namespace="nexus-lab"),
                spec=dict(replicas=2,selector=dict(matchLabels=labels),template=dict(metadata=dict(labels=labels),spec=spec)))

def watch(context,image,endpoint,apply):
    expected=manifest(image,endpoint)
    base=["kubectl","--context",context,"-n","nexus-lab","--request-timeout=8s"]
    idle=0
    while True:
        current=json.loads(subprocess.check_output(base+["get","deployment/nexus-worker","-o","json"]))
        spec=current["spec"]["template"]["spec"]["containers"][0]
        if spec["image"]!=image or not any(e.get("name")=="NEXUS_COORDINATOR" and e.get("value")==endpoint for e in spec["env"]):raise ValueError("目标与计划不符")
        n=current["spec"]["replicas"]
        req=urllib.request.Request(endpoint+"/internal/batch/load",b'{"Node":"pool-scaler"}',
                {"X-Worker":os.environ["NEXUS_WORKER_TOKEN"],"Content-Type":"application/json"})
        with urllib.request.build_opener(Direct).open(req,timeout=4) as r:
            if r.status!=200:raise ValueError("协调器未就绪")
            q=json.load(r)
        idle=idle+1 if q==0 else 0
        change=target(q,n,idle)
        print("queue",q,"replicas",n,"desired",change,flush=True)
        if apply and n!=change:
            subprocess.run(base+["scale","deployment/nexus-worker","--current-replicas="+str(n),"--resource-version="+current["metadata"]["resourceVersion"],"--replicas="+str(change)],check=True)
            idle=0
        time.sleep(10)

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("image");ap.add_argument("endpoint");ap.add_argument("--watch-context")
    ap.add_argument("--apply",action="store_true")
    a=ap.parse_args()
    if a.watch_context:watch(a.watch_context,a.image,a.endpoint,a.apply)
    else:print(json.dumps(manifest(a.image,a.endpoint),indent=2))
