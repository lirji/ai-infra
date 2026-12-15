"""仅初始化 Docker Desktop 的专用开发空间，不申请 RBAC 权限。"""
import json, pathlib,subprocess
base=["kubectl","--context","docker-desktop","--request-timeout=20s"]
here=pathlib.Path(__file__).resolve().parent
for kind,name in [("ns","nexus-lab"),("crd","inferenceservices.infra.nexus.ai")]:
    raw=subprocess.check_output(base+["get",kind,name,"--ignore-not-found","-o","json"])
    if raw and json.loads(raw)["metadata"].get("labels",{}).get("app.kubernetes.io/managed-by")!="nexus-lab":
        raise SystemExit("已有同名资源且归属不同，停止")
subprocess.run(base+["apply","-f",str(here/"lab.yaml")],check=True)
subprocess.run(base+["wait","--for=condition=Established","crd/inferenceservices.infra.nexus.ai"],check=True)
if not subprocess.check_output(base+["-n","nexus-lab","get","inferenceservices.infra.nexus.ai","nexus-chat","--ignore-not-found"]):
    subprocess.run(base+["create","-f",str(here/"demo.yaml")],check=True)
