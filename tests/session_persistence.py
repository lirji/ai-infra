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
    with open(os.devnull,"w") as log:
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


def request(base, headers=None, method="GET", expected=200, path=None):
    if headers is None:
        headers={"Authorization":"Basic "+base64.b64encode(("admin:"+password).encode()).decode()}
    path=path or {"GET":"tenancy","POST":"session?bootstrap=true","DELETE":"session"}[method]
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
        # 临时库持锁阻塞心跳，验证取数超时返回 503，释放后同一会话可继续使用。
        pulse="projects/1/pulse"
        request(a,keep,path=pulse)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            lock=pool.submit(sql,"begin;lock table policy in access exclusive mode;select pg_sleep(4);commit")
            for _ in range(40):
                if sql("select count(*) from pg_locks where relation='policy'::regclass and mode='AccessExclusiveLock' and granted")=="1":
                    break
                time.sleep(.05)
            else:raise AssertionError("未取得临时策略锁")
            request(a,keep,expected=503,path=pulse)
            lock.result()
        request(a,keep,path=pulse)
        print("心跳查询超时及同会话恢复通过",flush=True)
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
            # 旧工作区锁不再阻塞新签发。验证真实事务回滚后无槽位遗留。
            with concurrent.futures.ThreadPoolExecutor(1) as pool:
                lock=pool.submit(sql,"begin;select pg_advisory_xact_lock(26001,hashtext('test'));select pg_sleep(4);rollback")
                for _ in range(20):
                    if sql("select count(*) from pg_locks where locktype='advisory' and classid=26001 and granted")!="0":break
                    time.sleep(.05)
                else:raise AssertionError("工作区旧锁未生效")
                temporary=request(b,method="POST")
                assert not lock.done()
                request(a,temporary,"DELETE",204)
                lock.result()
            sql("""begin;insert into console_session(workspace,fingerprint,login,binding,expires_at)
                values('test',sha256('rollback'), 'temp', sha256('rollback'), now()+interval '1 hour');rollback;""")
            assert sql("select count(*) from console_session where workspace='test'")=="1"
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
        # 空闲时回收测试工作区的过期凭据，另一工作区在本次清理中不能受影响。
        sql("""insert into console_session(workspace,fingerprint,login,binding,expires_at)
          select w,sha256(i::text::bytea),'stale',sha256(i::text::bytea),now()-interval '1 minute'
          from generate_series(1,80) i cross join (values('test'),('untouched')) v(w);
          insert into console_session_proof
          select workspace,fingerprint,'test',substring(fingerprint for 12),fingerprint
          from console_session where login='stale'""")
        for _ in range(36):
            if sql("select count(*) from console_session where workspace='test' and login='stale'")=="0":break
            time.sleep(.4)
        assert sql("select count(*) from console_session_proof where workspace='test'")=="0"
        assert sql("select count(*) from console_session_proof where workspace='untouched'")=="80"
        request(d,changed)
        print("PASS idle session cleanup, credential cascade and workspace isolation")
    with control(credential=secrets.token_hex(24)) as e:
        request(e,changed,expected=401)
    print("容量竞争、重启、工作区隔离、过期和改密验证通过")


if __name__=="__main__":
    subprocess.run(docker+["createdb","-U","nexus",db],check=True)
    try:
        verify()
    finally:
        subprocess.run(docker+["dropdb","-U","nexus",db],check=True)
