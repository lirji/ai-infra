"""在无网络容器内使用真实 Linux 入口，验证摘流、失败交替和连续恢复。"""
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.request import urlopen
import subprocess
import time


class Probe(BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(getattr(self.server,"delay",0))
        self.send_response(204 if self.server.healthy else 503)
        self.end_headers()
        self.server.samples += 1

    def log_message(self, *args):
        pass


def node(port):
    server = HTTPServer(("127.0.0.1", port), Probe)
    server.healthy = True
    server.samples = 0
    Thread(target=server.serve_forever, daemon=True).start()
    return server


def read(path):
    with urlopen("http://127.0.0.1:19120/" + path, timeout=1) as response:
        return response.read().decode().strip()


def wait(check):
    for _ in range(100):
        try:
            if check():
                return
        except OSError:
            pass
        time.sleep(.03)
    raise AssertionError("探测状态未按预期收敛")


if __name__ == "__main__":
    a, b = node(19102), node(19109)
    proc = subprocess.Popen(["/gateway", "ingress"])
    try:
        wait(lambda: read("ready") == "2")
        a.delay=b.delay=.43
        time.sleep(1.8)
        assert read("ready")=="2"
        a.delay=b.delay=0
        time.sleep(.6)
        a.healthy = False
        wait(lambda: read("ready") == "1")
        for ok in (True, False, True):
            previous = a.samples
            a.healthy = ok
            wait(lambda: a.samples > previous)
            time.sleep(.05)
            assert read("ready") == "1"
        wait(lambda: read("ready") == "2")
        assert 'nexus_gateway_isolations_total{node="A"} 1' in read("metrics")
        assert 'nexus_gateway_isolations_total{node="B"} 0' in read("metrics")
        print("入口隔离、交替探测、连续恢复及计数通过")
    finally:
        proc.terminate()
        proc.wait(timeout=5)
