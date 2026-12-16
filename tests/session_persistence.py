"""验证真实临时 PostgreSQL 中的跨实例登录、吊销、过期、容量和故障恢复。"""
import base64
import concurrent.futures
from contextlib import contextmanager
import json
import os
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request

db = "nexus_session_"+secrets.token_hex(12)
docker = ["docker","compose","exec","-T","db"]
password = secrets.token_hex(24)


def sql(statement):
    # 只使用本次创建的隔离库。
    return subprocess.check_output(docker+["psql","-XqAt","-U","nexus","-d",db,
        "-v","ON_ERROR_STOP=1","-c",statement],text=True).strip()


@contextmanager
def control(workspace="test", credential=password):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    env=dict(PATH=os.environ["PATH"],HOME=os.environ["HOME"],DB_PASSWORD=os.environ["DB_PASSWORD"],
        ADMIN_PASSWORD=credential,TEAM_PASSWORD=secrets.token_hex(24),CONTROL_SERVICE_TOKEN=secrets.token_hex(24),
        NEXUS_PROVIDER="openai",NEXUS_WORKSPACE=workspace)
    base=f"http://127.0.0.1:{port}"
    with open(".local/session-isolated.log","a") as log:
        process=subprocess.Popen(["java","-XX:ActiveProcessorCount=2","-Xmx192m","-jar",
            "control/target/control-1.0-SNAPSHOT.jar",f"--server.port={port}",
            f"--spring.datasource.url=jdbc:postgresql://127.0.0.1:19432/{db}",
            "--management.tracing.enabled=false"],env=env,stdout=log,stderr=log)
    try:
        for _ in range(240):
            if process.poll() is not None:
                raise RuntimeError("临时控制面异常退出")
            try:
                with urllib.request.urlopen(base+"/actuator/health",timeout=2):
                    break
            except OSError:
                time.sleep(.25)
        else:
            raise TimeoutError("临时控制面未就绪")
        yield base+"/admin/v1/"
    finally:
        process.terminate()
        process.wait(timeout=30)


def request(base, headers=None, method="GET", expected=200):
    if headers is None:
        headers={"Authorization":"Basic "+base64.b64encode(("admin:"+password).encode()).decode()}
    path={"GET":"tenancy","POST":"session?bootstrap=true","DELETE":"session"}[method]
    req=urllib.request.Request(base+path,headers={**headers,"X-Nexus":"console"},method=method)
    try:
        response=urllib.request.urlopen(req,timeout=10)
    except urllib.error.HTTPError as e:
        response=e
    with response:
        if expected is not None:
            assert response.status==expected,(method,response.status,expected)
        if method=="POST" and expected==200:
            return {"Authorization":"Nexus "+json.load(response)["id"],
                    "Cookie":response.headers["Set-Cookie"].split(";")[0]}
        return response.status


def verify():
    with control() as a:
        keep=request(a,method="POST")
        revoke=request(a,method="POST")
        request(a,keep)
        with control() as b:
            request(b,keep)
            request(b,dict(keep,Cookie=revoke["Cookie"]),expected=401)
            request(b,revoke,"DELETE",204)
            request(a,revoke,expected=401)
            sql("alter table console_session rename to offline_session")
            request(a,keep,expected=503)
            sql("alter table offline_session rename to console_session")
            request(a,keep)
            print("跨实例读取、凭据隔离、撤销与存储故障恢复通过",flush=True)
            sql("""insert into console_session select 'test',sha256(i::text::bytea),'test',null,
                   sha256(i::text::bytea),now()+interval '1 hour' from generate_series(1,1022)i""")
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                results=list(pool.map(lambda url:request(url,method="POST",expected=None),[a,b]))
            assert sorted(results)==[200,429],results
            assert sql("select count(*) from console_session")=="1024"
            sql("delete from console_session where login='test'")
    with control("other") as c:
        request(c,keep,expected=401)
    with control() as d:
        request(d,keep)
        request(d,revoke,expected=401)
        sql("update console_session set expires_at=now()-interval '1 minute'")
        request(d,keep,expected=401)
        changed=request(d,method="POST")
        assert sql("select count(*) from console_session")=="1"
    with control(credential=secrets.token_hex(24)) as e:
        request(e,changed,expected=401)
    print("容量竞争、重启、工作区隔离、过期和改密验证通过")


if __name__=="__main__":
    subprocess.run(docker+["createdb","-U","nexus",db],check=True)
    try:
        verify()
    finally:
        subprocess.run(docker+["dropdb","-U","nexus",db],check=True)
