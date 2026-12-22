"""隔离启动边缘服务，验证控制面断开不会被误报为密码错误。"""
import base64
import http.server
import threading
from concurrent.futures import ThreadPoolExecutor
from edge_capacity import edge
import socket
import time
from urllib.parse import urlsplit
import urllib.error
import urllib.request

with socket.socket() as offline:
    # 保留一个未监听的端口，避免访问正在运行的控制面。
    offline.bind(("127.0.0.1",0))
    basic="Basic "+base64.b64encode(b"test:unused").decode()
    tokens=(basic,"Nexus "+"0"*48,"Bearer test")
    processes=[]
    with edge(f"http://127.0.0.1:{offline.getsockname()[1]}","--nexus.identity.capacity=1",processes=processes) as portal:
        port=urlsplit(portal).port
        for token in tokens:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/admin/v1/tenancy",
                headers={"Authorization":token})
            try:
                urllib.request.urlopen(request, timeout=8)
            except urllib.error.HTTPError as error:
                assert error.code == 503, error.code
            else:
                raise AssertionError("身份服务离线时必须拒绝访问")
        print("Basic、Bearer 和会话认证在控制面离线时均返回 503")
        # 在同一临时端口复现上游响应前断连。只允许重试身份 GET，不能重放原始写入。
        address=offline.getsockname()
        offline.close()
        class Control(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                assert self.path=="/admin/v1/identity"
                self.server.agent=self.headers.get("User-Agent")
                self.server.reads+=1
                if self.server.reads<=self.server.drops:
                    self.close_connection=True
                    return
                if self.server.hold:
                    self.server.entered.set()
                    self.server.release.wait(5)
                self.send_response(self.server.code)
                if self.server.code==429:self.send_header("Retry-After",self.server.retry)
                self.send_header("Content-Length","0")
                self.end_headers()
            def do_POST(self):
                self.server.writes+=1
                if self.path.endswith("/wait"):
                    self.rfile.read(int(self.headers["Content-Length"]))
                    self.server.entered.set()
                    assert self.server.release.wait(10)
                if self.path.endswith("/drop"):
                    self.rfile.read(int(self.headers.get("Content-Length","0")))
                    self.close_connection=True
                    return
                self.send_response(204)
                self.end_headers()
        with http.server.ThreadingHTTPServer(address,Control) as srv:
            srv.hold=False
            srv.retry="900"
            srv.entered=threading.Event()
            srv.release=threading.Event()
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            try:
                for token in tokens:
                    cases=[(1,200,204,2,1),(3,200,503,2,0),(0,401,401,1,0),(0,503,503,1,0),
                           (0,302,503,1,0),(0,429,429,1,0),
                           # 断连重订阅后沿用真实拒绝结果，不能继续重试或转发写入。
                           (1,401,401,2,0),(1,429,429,2,0),(1,503,503,2,0)]
                    for drops,code,expected,reads,writes in cases:
                        srv.reads=srv.writes=0
                        srv.drops,srv.code=drops,code
                        req=urllib.request.Request(f"http://127.0.0.1:{port}/admin/v1/test",data=b"{}",headers={"Authorization":token,"User-Agent":"NexusFixture/1"})
                        try:
                            with urllib.request.urlopen(req,timeout=8) as response:
                                status=response.status
                        except urllib.error.HTTPError as e:
                            status=e.code
                            if code==429:
                                assert e.headers.get("Retry-After")=="900",(token.split()[0],status)
                            e.close()
                        if not token.startswith("Nexus "):assert srv.agent=="NexusFixture/1"
                        assert (status,srv.reads,srv.writes)==(expected,reads,writes),(drops,code,status,srv.reads,srv.writes)
                # 业务端已收到写入后连接断开，入口没有依据判断是否提交，禁止重放。
                srv.reads=srv.writes=0
                srv.drops,srv.code=0,200
                req=urllib.request.Request(portal+"/admin/v1/drop",data=b"{}",headers={"Authorization":basic})
                try:
                    urllib.request.urlopen(req,timeout=8)
                    raise AssertionError("未确认的写入不应显示成功")
                except urllib.error.HTTPError as error:
                    assert 500<=error.code<600
                    error.close()
                assert (srv.reads,srv.writes)==(1,1),(srv.reads,srv.writes)
                # 身份服务响应缓慢时，队列外立即限流，不重放写入。名额释放后下一次必须恢复。
                srv.reads=srv.writes=0
                srv.drops,srv.code,srv.hold=0,200,True
                def write():
                    req=urllib.request.Request(portal+"/admin/v1/test",data=b"{}",headers={"Authorization":basic})
                    with urllib.request.urlopen(req,timeout=8) as response:
                        assert response.status==204
                with ThreadPoolExecutor(1) as pool:
                    pending=pool.submit(write)
                    try:
                        assert srv.entered.wait(3)
                        for token in tokens:
                            req=urllib.request.Request(portal+"/admin/v1/test",data=b"{}",headers={"Authorization":token})
                            try:
                                urllib.request.urlopen(req,timeout=2)
                                raise AssertionError("身份等待已满仍放行")
                            except urllib.error.HTTPError as e:
                                assert e.code==429 and e.headers.get("Retry-After")=="1",e.code
                                e.close()
                        assert (srv.reads,srv.writes)==(1,0)
                    finally:
                        srv.hold=False
                        srv.release.set()
                    pending.result()
                write()
                assert (srv.reads,srv.writes)==(2,2)
                print("入口限流不向下游放大请求，逐次鉴权、保留重试时间和释放名额通过")
                # 明确注销时即使中央已退出也应删除同名 Cookie。普通鉴权失败和暂时不可用不能误删。
                sid="0"*48
                other="1"*48
                for method,code,explicit,clear in [("DELETE",401,True,True),("DELETE",503,True,False),
                        ("DELETE",401,False,False),("GET",401,True,False)]:
                    srv.drops,srv.code=0,code
                    headers={"Authorization":"Nexus "+sid,"Cookie":f"nexus_sid_{sid}=x; nexus_sid_{other}=y"}
                    if explicit:headers["X-Nexus"]="console"
                    req=urllib.request.Request(f"http://127.0.0.1:{port}/admin/v1/session",headers=headers,method=method)
                    try:
                        urllib.request.urlopen(req,timeout=8)
                        raise AssertionError("未授权请求不应放行")
                    except urllib.error.HTTPError as error:
                        assert error.code==code
                        cookies=error.headers.get_all("Set-Cookie",[])
                        assert len(cookies)==int(clear),(method,code,cookies)
                        if clear:
                            assert cookies[0].startswith(f"nexus_sid_{sid}=;")
                            assert all(v.lower() in cookies[0].lower() for v in ("Path=/admin/v1","Max-Age=0","HttpOnly","SameSite=Strict")),cookies
                with urllib.request.urlopen(portal+"/actuator/prometheus",timeout=5) as metrics:
                    rows=metrics.read().decode().splitlines()
                    counts={k:float(v) for row in rows if row.startswith("nexus_identity_") for k,v in [row.split()]}
                    assert counts["nexus_identity_available"]==1
                    # 每种凭据先离线一次，再跑故障矩阵。断连重试共用一次计时，容量外的三次不计。
                    accepted=len(tokens)*(1+len(cases))+1+2+4
                    assert counts["nexus_identity_verification_seconds_count"]==accepted
                    assert counts["nexus_identity_verification_seconds_sum"]>0
                    for reason,multiplier in (("upstream",2),("capacity",1)):
                        assert counts['nexus_identity_rejected_total{reason="'+reason+'"}']==multiplier*len(tokens)
                    assert counts['nexus_identity_rejected_total{reason="unavailable"}']>=len(tokens)
                print("退出 401 定向清理配对 Cookie，普通请求和依赖故障保留 Cookie")
                # 确认上游已收到写入后再终止 JVM。入口停止接入新连接时必须仍然保留本次响应。
                srv.code,srv.drops,srv.hold=200,0,False
                srv.writes=0
                srv.release.clear()
                srv.entered.clear()
                with ThreadPoolExecutor(1) as pool:
                    req=urllib.request.Request(portal+"/admin/v1/wait",data=b"{}",headers={"Authorization":basic})
                    pending=pool.submit(urllib.request.urlopen,req,timeout=12)
                    try:
                        assert srv.entered.wait(3)
                        app,=processes
                        app.terminate()
                        deadline=time.monotonic()+5
                        while time.monotonic()<deadline:
                            try:
                                with socket.create_connection(("127.0.0.1",port),timeout=.25):pass
                            except ConnectionRefusedError:
                                break
                            time.sleep(.05)
                        else:raise AssertionError("入口未摘流")
                        assert app.poll() is None and not pending.done()
                    finally:
                        srv.release.set()
                    with pending.result() as response:
                        assert response.status==204 and srv.writes==1
                app.wait(timeout=15)
                print("SIGTERM 摘流后完成已接收的单笔管理写入")
            finally:
                srv.shutdown()
        print("身份断连恢复、持续失败上限、拒绝不重试和写请求单次转发通过")
