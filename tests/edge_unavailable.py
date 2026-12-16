"""隔离启动边缘服务，验证控制面断开不会被误报为密码错误。"""
import base64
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
    finally:
        proc.terminate()
        proc.wait(timeout=20)
