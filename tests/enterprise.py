"""真实 Keycloak、临时 PostgreSQL、独立边缘与浏览器的本机登录验收。"""
import base64,json,os,secrets,subprocess,tempfile,time,uuid,urllib.request
from pathlib import Path
from budget import run
from check import call

image="quay.io/keycloak/keycloak:26.4.7"
origin="http://127.0.0.1:19258"
issuer="http://127.0.0.1:19257/realms/dev"
subject=str(uuid.uuid4())
password=secrets.token_urlsafe(24)
client="nexus-ui"
audience="nexus-api"
realm=dict(realm="dev",enabled=True,sslRequired="none",users=[dict(id=subject,username="tester",firstName="Nexus",lastName="Test",email="test@example.invalid",emailVerified=True,enabled=True,credentials=[dict(type="password",value=password,temporary=False)])],
 clients=[dict(clientId=client,enabled=True,publicClient=True,standardFlowEnabled=True,redirectUris=[origin+"/"],webOrigins=[origin],
 attributes={"pkce.code.challenge.method":"S256"},
 protocolMappers=[dict(name="resource",protocol="openid-connect",protocolMapper="oidc-audience-mapper",config={"included.custom.audience":audience,"access.token.claim":"true","id.token.claim":"false"})])])

def ready(url,service=None):
    for _ in range(180):
        if service and service.poll()!=None:raise RuntimeError("独立验收服务启动失败")
        try:
            with urllib.request.urlopen(url,timeout=2) as res:
                if res.status==200:return
        except OSError:time.sleep(1)
    raise TimeoutError("登录服务未就绪")

def enterprise(base):
    auth={"Authorization":"Basic "+base64.b64encode(("admin:"+os.environ["ADMIN_PASSWORD"]).encode()).decode(),"X-Nexus":"console"}
    api=base+"/admin/v1/tenancy"
    project=call(api,dict(code="lab",title="企业",project="SSO",budget=1),auth)["project"]
    mapping=dict(action="FEDERATE",version=1,role="VIEWER",login="external",subject=subject)
    result=call(api+"/lab",mapping,auth)
    assert "password" not in result
    call(api+"/lab",dict(mapping,version=2,login="collision"),auth,409)
    with open(".local/idp-edge.log","w") as log:
        edge=subprocess.Popen(["java","-Xmx192m","-jar","edge/target/edge-1.0-SNAPSHOT.jar","--server.port=19259"],env=dict(PATH=os.environ["PATH"],HOME=os.environ["HOME"],NEXUS_CONTROL_PORT=base.split(":")[-1]),stdout=log,stderr=log)
        try:
            ready("http://127.0.0.1:19259/actuator/health",edge)
            subprocess.run(["node","enterprise-test.mjs"],cwd="nexus-console",env=dict(PATH=os.environ["PATH"],HOME=os.environ["HOME"],SSO_PASSWORD=password,SSO_PROJECT=str(project),ADMIN_PASSWORD=os.environ["ADMIN_PASSWORD"]),check=True,timeout=150)
        finally:
            edge.terminate()
            edge.wait(timeout=30)

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp:
        file=Path(temp)/"dev-realm.json"
        file.write_text(json.dumps(realm))
        file.chmod(0o644)
        # 可使用隔离的本机 Keycloak 发行目录，避免与工作区争用 Docker 虚拟机。
        home=os.getenv("NEXUS_TEST_KEYCLOAK")
        if home:
            import shutil
            dist=Path(temp)/"keycloak"
            shutil.copytree(home,dist,ignore=shutil.ignore_patterns("data"))
            folder=dist/"data/import"
            folder.mkdir(parents=True)
            shutil.copy(file,folder)
            log=open(".local/keycloak.log","w")
            svc=subprocess.Popen([str(dist/"bin/kc.sh"),"start-dev","--http-host=127.0.0.1","--http-port=19257","--import-realm"],stdout=log,stderr=log,env=dict(PATH=os.environ["PATH"],HOME=temp,JAVA_OPTS_APPEND="-XX:ActiveProcessorCount=2 -Xmx384m"))
        else:
            # 临时身份服务启动会编译和导入测试域。与工作区共享 Docker 时为控制面保留调度余量。
            cid=subprocess.check_output(["docker","run","-d","--rm","--cpus=2","--cpu-shares=256",
                "-e","JAVA_OPTS_APPEND=-XX:ActiveProcessorCount=2 -Xmx384m","-p","127.0.0.1:19257:8080","-v",str(file)+":/opt/keycloak/data/import/dev-realm.json:ro",image,"start-dev","--import-realm"],text=True).strip()
        try:
            ready(issuer+"/.well-known/openid-configuration",svc if home else None)
            run(enterprise,dict(NEXUS_OIDC_ISSUER=issuer,NEXUS_OIDC_AUDIENCE=audience,NEXUS_OIDC_CLIENT=client))
        finally:
            if home:
                svc.terminate()
                svc.wait(timeout=30)
                log.close()
            else:subprocess.run(["docker","stop",cid],check=True,stdout=subprocess.DEVNULL)
