"""GPU 测试环境清单生成器。只输出清单，不创建资源或下载权重。"""
import argparse,json,pathlib,re,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"runtime"))
from gpu_lab import command,PORTS

def plan(engine,image,pvc,model_digest,tp,pp,replicas,quota,namespace,pool,served_model="nexus-chat"):
    for name in [namespace,pvc,pool]:
        if len(name)>63 or not re.fullmatch("[a-z](?:[-a-z0-9]*[a-z0-9])?",name):
            raise ValueError("资源名称不合法")
    if not re.fullmatch(r"[a-z0-9./:_-]+@sha256:[0-9a-f]{64}",image) or not re.fullmatch("[0-9a-f]{64}",model_digest):
        raise ValueError("镜像和模型制品需要固定摘要")
    if min(tp,pp,replicas)<1 or tp*pp*(replicas+1)>quota:
        raise ValueError("资源池需预留一个滚动更新副本")
    argv=command(engine,"/weights",tp,pp)
    argv[argv.index("127.0.0.1")]="0.0.0.0"
    if served_model not in ("nexus-chat","vision-default","embedding-default","rerank-default","asr-default","tts-default"):
        raise ValueError("未支持的专用部署名称")
    argv[argv.index("--served-model-name")+1]=served_model
    port=PORTS[engine]
    name="nexus-"+engine+("-"+served_model if served_model!="nexus-chat" else "")
    labels={"app.kubernetes.io/name":name}
    meta=dict(name=name,namespace=namespace,labels=labels)
    limits={"nvidia.com/gpu":str(tp*pp),"memory":"16Gi","cpu":"4"}
    probe={"httpGet":{"path":"/health","port":port},"periodSeconds":5,"timeoutSeconds":3}
    container=dict(name="engine",image=image,command=argv,ports=[dict(containerPort=port)],
        env=[dict(name="HF_HUB_OFFLINE",value="1")],
        resources=dict(limits=limits,requests=limits),startupProbe=dict(probe,failureThreshold=180),
        readinessProbe=dict(probe,failureThreshold=2),
        securityContext=dict(allowPrivilegeEscalation=False),
        volumeMounts=[dict(name="model",mountPath="/weights",readOnly=True),dict(name="shared",mountPath="/dev/shm")])
    pod=dict(automountServiceAccountToken=False,terminationGracePeriodSeconds=90,
        nodeSelector={"infra.nexus.ai/pool":pool},containers=[container],
        topologySpreadConstraints=[dict(maxSkew=1,topologyKey="kubernetes.io/hostname",whenUnsatisfiable="ScheduleAnyway",labelSelector=dict(matchLabels=labels))],
        volumes=[dict(name="model",persistentVolumeClaim=dict(claimName=pvc,readOnly=True)),
                 dict(name="shared",emptyDir=dict(medium="Memory",sizeLimit="4Gi"))])
    deploy=dict(apiVersion="apps/v1",kind="Deployment",metadata=meta,spec=dict(
        replicas=replicas,selector=dict(matchLabels=labels),strategy=dict(type="RollingUpdate",rollingUpdate=dict(maxUnavailable=0,maxSurge=1)),
        template=dict(metadata=dict(labels=labels,annotations={"infra.nexus.ai/model-sha256":model_digest}),spec=pod)))
    service=dict(apiVersion="v1",kind="Service",metadata=meta,spec=dict(
        selector=labels,ports=[dict(name="http",port=port,targetPort=port)]))
    return dict(apiVersion="v1",kind="List",items=[deploy,service])

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("engine",choices=["vllm","sglang"])
    for field in ("image","pvc","model_digest","namespace","pool"):
        parser.add_argument("--"+field.replace("_","-"),required=True)
    for field in ("tp","pp","replicas","quota"):
        parser.add_argument("--"+field,type=int,default=1,required=field=="quota")
    print(json.dumps(plan(**vars(parser.parse_args())),indent=2))
