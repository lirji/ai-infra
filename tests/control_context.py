"""在无外网和宿主机端口的临时容器中核对请求上限、身份与 W3C 追踪上下文。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.client import HTTPResponse
import json
import os
from pathlib import Path
import secrets
import select
import socket
import time
from urllib.error import HTTPError
from urllib.request import urlopen

from capacity import login, WORKSPACE
import check


PORT=19101
BASE=f"http://127.0.0.1:{PORT}"
ADDRESS=("127.0.0.1",PORT)


def check_workers(virtual):
    """平台模式的请求栈必须出现 Tomcat 工作线程。虚拟线程不进入 JDK 21 的平台线程清单。"""
    with urlopen(BASE+"/actuator/threaddump",timeout=5) as response:
        names=[t["threadName"] for t in json.load(response)["threads"]]
    server=[name for name in names if name.startswith("http-nio-")]
    assert any(name.endswith("-Acceptor") for name in server)
    assert any("-exec-" in name for name in server)!=virtual
    print("PASS expected HTTP thread mode",virtual)


def check_connections():
    """前 768 条保持连接。下一条只排队，释放名额后不重发即可完成。"""
    request=b"GET /actuator/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: keep-alive\r\n\r\n"
    def receive(conn):
        with HTTPResponse(conn) as response:
            response.begin()
            assert response.status==200 and not response.will_close
            assert json.loads(response.read())["status"]=="UP"
    with ExitStack() as stack:
        def connect():
            return stack.enter_context(socket.create_connection(ADDRESS,timeout=4))
        opened=[connect() for _ in range(768)]
        opened[-1].sendall(request)
        receive(opened[-1])
        next_client=connect()
        next_client.sendall(request)
        assert not select.select([next_client],[],[],.35)[0],"连接上限未生效"
        opened[0].close()
        receive(next_client)
    print("PASS connector stops at 768 and resumes after one closes")


def descendants(spans,roots):
    """Spring Security 可能插入多层过滤器跨度，沿父子关系验证，不能只按同一 trace 猜测。"""
    found=set(roots)
    while True:
        added={s["spanID"] for s in spans if any(r["spanID"] in found for r in s["references"])}-found
        if not added:return found
        found.update(added)


def check_trace(via_edge=False):
    who=[login(BASE),login(BASE,"viewer")]
    expected={"a"+secrets.token_hex(16)[1:]:("b"+secrets.token_hex(8)[1:],i%2) for i in range(24)}
    def request(trace):
        parent,role=expected[trace]
        result=check.call(("http://127.0.0.1:19100" if via_edge else BASE)+WORKSPACE,headers=dict(who[role],traceparent=f"00-{trace}-{parent}-01"),
                          status=403 if role else 200)
        if not role:assert "totals" in result
    with ThreadPoolExecutor(12) as pool:
        list(pool.map(request,expected))
    # Jaeger 只驻留在本轮隔离网络内。只报告计数，不打印原始属性、请求头或响应。
    private=[os.environ[name+"_PASSWORD"] for name in ("ADMIN","VIEWER")]
    for headers in who:
        private.extend([headers["Authorization"].split()[-1],headers["Cookie"].split("=")[1]])
    pending=set(expected)
    missing={}
    database=0
    deadline=time.monotonic()+30
    while pending and time.monotonic()<deadline:
        time.sleep(1)
        for trace in tuple(pending):
            try:
                with urlopen("http://127.0.0.1:16686/api/traces/"+trace,timeout=4) as response:
                    data=json.load(response).get("data")
            except HTTPError as error:
                if error.code==404:continue
                raise
            if not data:continue
            assert len(data)==1 and data[0]["traceID"]==trace
            encoded=json.dumps(data)
            assert all(value not in encoded for value in private)
            parent,role=expected[trace]
            spans=[s for s in data[0]["spans"] if s["operationName"].startswith("http get") and
                   any(r["traceID"]==trace and r["spanID"]==parent for r in s["references"])]
            if not spans:continue
            assert len(spans)==1
            values={t["key"]:str(t["value"]) for t in spans[0]["tags"]}
            status=values.get("http.status_code",values.get("http.response.status_code",values.get("status")))
            assert status==("403" if role else "200")
            if via_edge:
                operations={s["operationName"] for s in data[0]["spans"]}
                missing[trace]=sorted(operations)
                children=data[0]["spans"]
                tree=descendants(children,{spans[0]["spanID"]})
                identities=descendants(children,{s["spanID"] for s in children if s["operationName"]=="http get /admin/v1/identity"
                                                 and s["spanID"] in tree})
                lookups=[s for s in children if s["operationName"]=="nexus.session.lookup"
                         and any(r["spanID"] in identities for r in s["references"])]
                if not lookups:continue
                assert len(lookups)==1
                tags={t["key"]:t["value"] for t in lookups[0]["tags"]}
                assert tags["outcome"]=="success" and tags["read"] in ("database","coalesced")
                if tags["read"]=="database":
                    if not any(s["operationName"]=="nexus.mapper" and
                               any(r["spanID"]==lookups[0]["spanID"] for r in s["references"]) for s in children):continue
                    database+=1
            pending.remove(trace)
    if pending:print("missing span names", [missing.get(t,[]) for t in pending][:3])
    assert not pending,f"{len(pending)} 个请求没有对应的服务端追踪"
    if via_edge:
        assert database>0
        print("PASS identity lookups",database,"database",len(expected)-database,"coalesced")
    print("PASS 24 independent parents, status and role isolation, no credentials in traces")


def run():
    from edge_pod import Fixture
    with ExitStack() as stack:
        db=Fixture(stack)
        db.wait(db.pg,"pg_isready","-h","127.0.0.1","-p","19432","-U","nexus")
        db.launch("jaegertracing/all-in-one:1.57",env={"COLLECTOR_OTLP_ENABLED":"true","SPAN_STORAGE_TYPE":"memory",
                  "MEMORY_MAX_TRACES":"1500"})
        for mode in (True,False):
            control=db.java("control",PORT,trace=True,http_virtual=None if mode else False)
            db.wait(control,"curl","-fsS","--max-time","4",BASE+"/actuator/health")
            print("HTTP virtual",mode,flush=True)
            db.launch("nexus-local/jobs:current","-B","-c",
                      f"import control_context as test; test.check_workers({mode}); test.check_trace(); test.check_connections()",
                      opts=("--entrypoint","python3","-v",f"{Path('tests').resolve()}:/tests:ro","-w","/tests"),
                      env={k:db.auth[k] for k in ("ADMIN_PASSWORD","VIEWER_PASSWORD")})
            if mode:
                edge=db.java("edge",19100,trace=True)
                db.wait(edge,"curl","-fsS","--max-time","4","http://127.0.0.1:19100/actuator/health")
                db.launch("nexus-local/jobs:current","-B","-c","import control_context as test; test.check_trace(True)",
                          opts=("--entrypoint","python3","-v",f"{Path('tests').resolve()}:/tests:ro","-w","/tests"),
                          env={k:db.auth[k] for k in ("ADMIN_PASSWORD","VIEWER_PASSWORD")})
                db.stop(edge)
            db.stop(control)


if __name__=="__main__":
    run()
