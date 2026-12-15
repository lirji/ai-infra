"""只读取明确指定的实验集群和本机 OIDC 文件，检查跨主机放置和登录前提。"""
import argparse,json,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from identity_plan import validate

def capacity(nodes,width):
    if width<1:raise ValueError("每个副本需要至少一张卡")
    ready={}
    for node in nodes:
        if node["spec"].get("unschedulable") or not any(c["type"]=="Ready" and c["status"]=="True" for c in node["status"]["conditions"]):continue
        host=node["metadata"]["labels"].get("kubernetes.io/hostname")
        if host:ready[host]=max(ready.get(host,0),int(node["status"]["allocatable"].get("nvidia.com/gpu",0)))
    return dict(hosts=len(ready),multiHost=len(ready)>=2,gpuHosts=sum(v>=width for v in ready.values()),gpuSlots=sum(v//width for v in ready.values()))
if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--context",required=True)
    ap.add_argument("--cards-per-replica",type=int,default=1)
    ap.add_argument("--oidc",type=Path,nargs=2)
    args=ap.parse_args()
    nodes=json.loads(subprocess.check_output(["kubectl","--context",args.context,"--request-timeout=6s","get","nodes","-o","json"]))
    result=capacity(nodes["items"],args.cards_per_replica)
    result["oidcGroups"]=len(validate(*[json.loads(p.read_text()) for p in args.oidc])) if args.oidc else None
    print(json.dumps(result))
    if not (result["multiHost"] and result["gpuHosts"]>=2 and result["oidcGroups"]):raise SystemExit(2)
