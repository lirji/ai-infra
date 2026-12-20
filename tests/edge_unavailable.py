"""隔离启动边缘服务，验证控制面断开不会被误报为密码错误。"""
import base64
import http.server
import threading
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.error
import urllib.request

root = Path(__file__).resolve().parents[1]
with socket.socket() as offline, socket.socket() as listener:
    # 保留一个未监听的端口，避免访问正在运行的控制面。
    offline.bind(("127.0.0.1", 0))
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    listener.close()
    proc = subprocess.Popen([
        "java", "-XX:ActiveProcessorCount=2", "-Xmx192m", "-jar",
        str(root / "edge/target/edge-1.0-SNAPSHOT.jar"),
        f"--server.port={port}", "--management.tracing.enabled=false",
    ], env={"PATH": os.environ["PATH"], "NEXUS_CONTROL_PORT": str(offline.getsockname()[1])},
        stdout=subprocess.DEVNULL)
    try:
        for _ in range(180):
            if proc.poll() is not None:
                raise RuntimeError("临时入口启动失败")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                time.sleep(.25)
        for token in ["Basic "+base64.b64encode(b"test:unused").decode(), "Nexus "+"0"*48]:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/admin/v1/tenancy",
                headers={"Authorization":token})
            try:
                urllib.request.urlopen(request, timeout=8)
            except urllib.error.HTTPError as error:
                assert error.code == 503, error.code
            else:
                raise AssertionError("身份服务离线时必须拒绝访问")
        print("Basic 和会话认证在控制面离线时均返回 503")
        # 在同一临时端口复现上游响应前断连。只允许重试身份 GET，不能重放原始写入。
        address=offline.getsockname()
        offline.close()
        class Control(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                assert self.path=="/admin/v1/identity"
                self.server.reads+=1
                if self.server.reads<=self.server.drops:
                    self.close_connection=True
                    return
                self.send_response(self.server.code)
                self.send_header("Content-Length","0")
                self.end_headers()
            def do_POST(self):
                self.server.writes+=1
                self.send_response(204)
                self.end_headers()
        with http.server.ThreadingHTTPServer(address,Control) as srv:
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            try:
                for token in ["Basic "+base64.b64encode(b"test:unused").decode(),"Nexus "+"0"*48]:
                    cases=[(1,200,204,2,1),(3,200,503,2,0),(0,401,401,1,0),(0,503,503,1,0)]
                    if token.startswith("Basic "):
                        # 应急密码被锁定时保留限流状态，不重放认证或原始写入。
                        cases.append((0,429,429,1,0))
                    for drops,code,expected,reads,writes in cases:
                        srv.reads=srv.writes=0
                        srv.drops,srv.code=drops,code
                        req=urllib.request.Request(f"http://127.0.0.1:{port}/admin/v1/test",data=b"{}",headers={"Authorization":token})
                        try:
                            with urllib.request.urlopen(req,timeout=8) as response:
                                status=response.status
                        except urllib.error.HTTPError as e:
                            status=e.code
                        assert (status,srv.reads,srv.writes)==(expected,reads,writes),(drops,code,status,srv.reads,srv.writes)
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
                print("退出 401 定向清理配对 Cookie，普通请求和依赖故障保留 Cookie")
            finally:
                srv.shutdown()
        print("身份断连恢复、持续失败上限、拒绝不重试和写请求单次转发通过")
    finally:
        proc.terminate()
        proc.wait(timeout=20)
