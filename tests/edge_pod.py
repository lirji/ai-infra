"""在无外部网络、无宿主端口的专属命名空间运行双代理、双控制面与压测客户端。"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

from capacity import refresh, seed


def docker(*args,stdin=None,timeout=60,env=None):
    return subprocess.check_output(["docker",*args],input=stdin,text=True,timeout=timeout,env=env).strip()


class Fixture:
    """仅持有本次随机创建的临时数据库容器编号。清理不使用名称、标签或列表过滤。"""
    def __init__(self,stack):
        self.stack=stack
        self.running=set()
        self.network="none"
        self.auth={key:secrets.token_hex(24) for key in ("ADMIN_PASSWORD","TEAM_PASSWORD","DB_PASSWORD",
                                                       "VIEWER_PASSWORD","CONTROL_SERVICE_TOKEN")}
        self.pg=self.launch("postgres:16-alpine","postgres","-c","listen_addresses=127.0.0.1","-p","19432",
                    opts=("--tmpfs","/var/lib/postgresql/data:size=512m"),
                    env=dict(POSTGRES_USER="nexus",POSTGRES_DB="nexus",POSTGRES_PASSWORD=self.auth["DB_PASSWORD"]))
        self.network="container:"+self.pg

    def launch(self,image,*args,opts=(),env=None):
        spec=["run","--rm","--pull=never","--network",self.network,"--log-driver=none",*opts]
        for name in env or {}:
            spec.extend(["-e",name])
        # 临时库只使用本轮生成的合成凭据，命令行、异常和测试输出均不能包含它们。
        settings=dict(os.environ,**(env or {}))
        if image=="nexus-local/jobs:current":
            subprocess.run(["docker",*spec,image,*args],check=True,timeout=600,env=settings)
            return
        cid=docker(*spec,"-d",image,*args,env=settings)
        self.running.add(cid)
        self.stack.callback(self.stop,cid)
        return cid

    def stop(self,cid):
        if cid in self.running:
            docker("stop","-t","12",cid)
            self.running.remove(cid)

    def wait(self,cid,*probe):
        for _ in range(120):
            if subprocess.run(["docker","exec",cid,*probe],stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,timeout=6).returncode==0:
                return
            if docker("inspect","-f","{{.State.Running}}",cid)!="true":
                raise RuntimeError("隔离测试容器已退出")
            time.sleep(.3)
        raise TimeoutError("隔离测试服务未就绪")

    def sql(self,query):
        return docker("exec","-i",self.pg,"psql","-U","nexus","-p","19432","-XqAt",
                      "-v","ON_ERROR_STOP=1",stdin=query)

    def java(self,name,port,*,trace=False,http_virtual=None):
        path=Path(f"{name}/target/{name}-1.0-SNAPSHOT.jar").resolve(strict=True)
        env=dict(MANAGEMENT_TRACING_ENABLED=str(trace).lower(),SERVER_PORT=str(port))
        if trace:
            # 额外端点只对无网络的临时命名空间开放。验证平台工作线程是否随模式切换。
            env["MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE"]="health,prometheus,threaddump"
            env["MANAGEMENT_OTLP_TRACING_ENDPOINT"]="http://127.0.0.1:4318/v1/traces"
        if http_virtual is not None:
            assert name=="control" and type(http_virtual) is bool
            env["SPRING_APPLICATION_JSON"]=json.dumps({"nexus.http.virtual-threads":http_virtual})
        if getattr(self,"c1_only",False):
            env["JAVA_TOOL_OPTIONS"]="-XX:TieredStopAtLevel=1"
        if name=="edge" and hasattr(self,"connections"):
            env["SPRING_APPLICATION_JSON"]=json.dumps({"nexus.identity.max-connections":self.connections})
        heap=192
        if name=="control":
            heap=256
            env.update(self.auth,NEXUS_PROVIDER="openai",NEXUS_WORKSPACE="capacity",
                       SPRING_DATASOURCE_HIKARI_MINIMUM_IDLE="2")
        # 与实际镜像一样从容器内读取 JAR，避免跨宿主机逐个加载类影响延迟。
        return self.launch("nexus-local/java:current","-ec",
                    "cp /candidate.jar /tmp/fixture.jar; exec java -XX:ActiveProcessorCount=2 "
                    f"-Xmx{heap}m -jar /tmp/fixture.jar",
                    opts=("--entrypoint","/bin/sh","-v",f"{path}:/candidate.jar:ro","--memory","640m"),env=env)


def launch_router(db,port,diagnose):
    """仅诊断轮在无外部网络的共享命名空间追加只读统计。原文件与常驻代理不变。"""
    if port not in (19136,19137) or db.network!="container:"+db.pg:
        raise ValueError("代理只允许使用本次隔离数据库的网络")
    cfg=Path("deploy/docker/control.cfg").resolve(strict=True)
    if diagnose:
        folder=Path(db.stack.enter_context(tempfile.TemporaryDirectory()))
        original=cfg.read_text()
        cfg=folder/"proxy.cfg"
        cfg.write_text(original+f"""
listen edge_stats
  bind 127.0.0.1:{port+2}
  stats enable
  stats uri /pool
""")
        cfg.chmod(0o644)
    return db.launch("nexus-local/state-proxy:16",opts=("-v",f"{cfg}:/etc/nexus.cfg:ro"),
                     env=dict(CHECK_PORT=str(port)))


def run(size,levels,rounds,*,diagnose=False,check_slo=False,export=False,c1_only=False,connections=32):
    with ExitStack() as stack:
        db=Fixture(stack)
        db.c1_only=c1_only
        db.connections=connections
        print("identity connections",connections,flush=True)
        print("isolated JVM profile", "C1 experiment" if c1_only else "default",flush=True)
        db.wait(db.pg,"pg_isready","-h","127.0.0.1","-p","19432","-U","nexus")
        controls={}
        for port in (19134,19135):
            cid=controls[port]=db.java("control",port)
            db.wait(cid,"curl","-fsS","--max-time","4",f"http://127.0.0.1:{port}/actuator/health")
        db.sql("""insert into api_key(id,project,digest,label,expires)
                values('00000000-0000-0000-0000-000000000001',1,repeat('e',64),'sample',now()+interval '1 day')""")
        seed(db,size,90)
        refresh(db)
        routers=[]
        for port in (19136,19137):
            cid=launch_router(db,port,diagnose)
            routers.append(cid)
            db.wait(cid,"wget","-T","4","-qO-",f"http://127.0.0.1:{port}/ready")
        def available(router,port):
            return docker("exec",router,"wget","-T","3","-qO-",f"http://127.0.0.1:{port}/ready/console")
        for cid,port in zip(routers,(19136,19137),strict=True):
            assert available(cid,port)=="2"
        edge=db.java("edge",19100)
        db.wait(edge,"curl","-fsS","--max-time","4","http://127.0.0.1:19100/actuator/health")
        def benchmark(levels,rounds,sample=False):
            profile="C1" if c1_only else "default"
            code=f"from edge_capacity import trial; trial('http://127.0.0.1:19100',{size},{levels},{rounds},diagnose={sample},check_slo={check_slo},export={export},profile={profile!r},connections={connections})"
            db.launch("nexus-local/jobs:current","-B","-c",code,
                      opts=("--entrypoint","python3","-v",f"{Path('tests').resolve()}:/tests:ro","-w","/tests"),
                      env={k:db.auth[k] for k in ("ADMIN_PASSWORD","VIEWER_PASSWORD")})
        try:
            benchmark(levels,rounds,diagnose)
        finally:
            total=0
            for port,cid in controls.items():
                raw=docker("exec",cid,"curl","-fsS",f"http://127.0.0.1:{port}/actuator/prometheus")
                def values(prefix,label=""):
                    return [float(line.split()[-1]) for line in raw.splitlines()
                            if line.startswith(prefix) and label in line]
                reads=int(sum(values("http_server_requests_seconds_count{",'uri="/admin/v1/identity"')))
                total+=reads
                waits=values("hikaricp_connections_acquire_seconds_max")
                errors=values("hikaricp_connections_timeout_total")
                print("control",port,"identity",reads,"acquire_max_ms",[round(x*1000,2) for x in waits],
                      "timeouts",errors,flush=True)
                assert waits and errors and not any(errors) and reads>0
            raw=docker("exec",edge,"curl","-fsS","http://127.0.0.1:19100/actuator/prometheus")
            print("probe",[line for line in raw.splitlines() if line.startswith("nexus_identity_")])
        # 每次独立核验只计一次，若网络中断重连，后端实际调用量可以更高。
        measured,=[int(float(line.split()[-1])) for line in raw.splitlines()
                   if line.startswith("nexus_identity_verification_seconds_count ")]
        assert sum(levels)*rounds<=measured<=total,(measured,total)
        assert "nexus_identity_available 544.0" in raw.splitlines()
        # 在临时网络中真实移除一个控制面和一台代理。另一台应同时接管认证和业务读请求。
        db.stop(controls[19135])
        db.stop(routers[1])
        db.wait(routers[0],"wget","-T","4","-qO-","http://127.0.0.1:19136/ready")
        for _ in range(30):
            if available(routers[0],19136)=="1":break
            time.sleep(.2)
        else:raise AssertionError("已停控制面仍在读队列中")
        benchmark((20,),1)
        print("PASS one proxy and one controller left, authorization and both reports available")
