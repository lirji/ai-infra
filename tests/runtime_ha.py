"""核对实时节点、受限 TLS 路由及 Vault 单次读取，不生成推理请求。"""
import json
import subprocess
import sys
from pathlib import Path
sys.path.insert(0,"deploy/docker")
import local_vault

def capture(*args):
    return subprocess.check_output(args,timeout=15,text=True).strip()

def resource(kind):
    return json.loads(capture("kubectl","--context","docker-desktop","-n","nexus-runtime","get",kind,"-o","json"))

def cluster():
    pods=resource("pods")["items"]
    current={p["metadata"]["uid"] for p in pods if p["metadata"].get("labels",{}).get("app.kubernetes.io/instance")=="nexus-worker"
             and not p["metadata"].get("deletionTimestamp") and any(c["type"]=="Ready" and c["status"]=="True" for c in p["status"].get("conditions",[]))}
    active=set(capture("docker","exec","nexus-openai-db-1","psql","-U","nexus","-Atc",
        "select node from worker_heartbeat where seen>now()-interval '6 seconds'").splitlines())
    assert current==active and 2<=len(active)<=6
    hpa=resource("hpa/keda-hpa-nexus-worker")["status"]
    assert any(c["type"]=="ScalingActive" and c["status"]=="True" for c in hpa["conditions"])
    assert hpa["currentMetrics"][0]["external"]["metric"]["name"]=="s0-prometheus"
    tls=Path(".local/worker-tls")
    ip=(tls/"ip").read_text().strip()
    def api(path,*extra):
        return capture("curl","--noproxy","*","-sS","--max-time","6","--cacert",str(tls/"ca.crt"),
            "--connect-to",ip+":8081:127.0.0.1:19220",*extra,"https://"+ip+":8081"+path)
    # 即使用户提供不同查询，入口也只能返回绑定的队列聚合值。
    result=json.loads(api("/api/v1/query?query=vector%28-1%29"))["data"]["result"]
    assert len(result)==1 and result[0]["metric"]=={} and float(result[0]["value"][1])>=0
    code=("-o","/dev/null","-w","%{http_code}")
    assert api("/internal/batch/heartbeat","-X","POST",*code)=="403"
    assert api("/admin/v1/projects/1",*code)=="404"
    print("Kubernetes 节点与心跳一致",len(active),"KEDA 指标可用，未授权调用已拒绝")

def vault():
    key=local_vault.read_key()
    pod=capture("docker","compose","-f","deploy/docker/compose.yaml","ps","-q","pod")
    assert pod
    subprocess.run(["docker","exec","-i",pod,"cmp","-s","/keys/openai","-"],input=key,timeout=10,check=True)
    assert not local_vault.INIT.exists()
    print("Vault 与网关内存凭据一致，初始化材料已清理")

if __name__=="__main__":
    if Path(".local/cluster-workers").exists():cluster()
    if local_vault.MARKER.exists():vault()
