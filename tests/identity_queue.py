"""隔离真实入口。占满身份池，分别验证连接等待和已发出的请求耗尽总预算。"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Barrier, Event, Lock, Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from edge_capacity import edge
from edge_metrics import parse


class Server(ThreadingHTTPServer):
    request_queue_size=64


class Control(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    clients=set()

    def handle(self):
        try:super().handle()
        except ConnectionResetError:
            # 注入超时后入口主动断开连接。
            if not full.is_set():raise

    def log_message(self,*args):
        pass

    def do_GET(self):
        assert self.path=="/admin/v1/identity"
        with lock:
            self.clients.add(self.client_address)
            server.reads+=1
            if server.reads==connections:full.set()
        release.wait(10)
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        assert self.path=="/admin/v1/test"
        with lock:server.writes+=1
        self.send_response(204)
        self.end_headers()


def write(barrier=None):
    if barrier:barrier.wait(timeout=5)
    req=Request(portal+"/admin/v1/test",data=b"",headers={"Authorization":"Bearer test"})
    try:
        with urlopen(req,timeout=10) as response:return response.status,None
    except HTTPError as error:
        error.close()
        return error.code,error.headers.get("Retry-After")


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--connections",type=int,choices=(16,24,32,40))
    n=parser.parse_args().connections
    connections=n or 32
    options=[f"--nexus.identity.max-connections={n}"] if n else []
    full,release,lock=Event(),Event(),Lock()
    with Server(("127.0.0.1",0),Control) as server:
        server.reads=server.writes=0
        Thread(target=server.serve_forever,daemon=True).start()
        try:
            with edge(f"http://127.0.0.1:{server.server_port}",*options) as portal, ThreadPoolExecutor(connections+1) as pool:
                # 首次加载认证过滤器和连接池不计入注入故障的时差。同步发出 N+1 次，不能预设排队的是哪条。
                release.set()
                for _ in range(5):assert write()==(204,None)
                assert (server.reads,server.writes)==(5,5)
                assert len(Control.clients)==1,Control.clients
                release.clear()
                server.reads=server.writes=0
                barrier=Barrier(connections+1)
                calls=[pool.submit(write,barrier) for _ in range(connections+1)]
                assert full.wait(5)
                results=Counter(call.result() for call in calls)
                assert results=={(429,"1"):1,(503,None):connections},results
                assert (server.reads,server.writes)==(connections,0)
                release.set()
                assert write()==(204,None)
                assert (server.reads,server.writes)==(connections+1,1)
                with urlopen(portal+"/actuator/prometheus",timeout=5) as response:
                    rows=response.read().decode().splitlines()
                    counts={k:float(v) for row in rows if row.startswith("nexus_identity_") for k,v in [row.split()]}
                    queue=parse("\n".join(rows))
                    assert queue["identity_queue_error_count"]==1 and queue["identity_queue_error_ms"]>0,queue
                    assert queue["queue_timeouts"]==1
                    assert counts["nexus_identity_available"]==544
                    assert counts["nexus_identity_verification_seconds_count"]==connections+7
                    assert counts["nexus_identity_queue_timeouts_total"]==1
                    assert counts['nexus_identity_rejected_total{reason="capacity"}']==1
                    assert counts['nexus_identity_rejected_total{reason="unavailable"}']==connections
                print("PASS identity acquisition timeout, total deadline, no write replay and recovery")
        finally:
            release.set()
            server.shutdown()
