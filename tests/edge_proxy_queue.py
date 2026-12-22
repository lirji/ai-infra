"""用真实 HAProxy 和回环后端验证读队列耗尽的信号及恢复，不占用宿主端口。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time

from edge_metrics import proxy_delta, proxy_metrics


def read(port=19101, path="/admin/v1/identity"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=12)
    try:
        conn.request("GET", path)
        with conn.getresponse() as response:
            return response.status, response.read()
    finally:
        conn.close()


def stats():
    code, data = read(19138, "/pool;csv")
    assert code == 200
    return proxy_metrics(data.decode())


def exercise():
    """仅由独立无外网容器调用，健康探针始终正常，只有身份请求等待释放。"""
    release, filled = threading.Event(), threading.Event()
    guard = threading.Lock()
    hits = 0

    class Server(ThreadingHTTPServer):
        request_queue_size = 64

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            nonlocal hits
            if self.path == "/admin/v1/identity":
                with guard:
                    hits += 1
                    if hits == 20:
                        filled.set()
                release.wait(15)
            else:
                assert self.path == "/actuator/health"
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    with ExitStack() as stack:
        for port in (19134, 19135):
            server = stack.enter_context(Server(("127.0.0.1", port), Handler))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
        for _ in range(40):
            if read(19136, "/ready/console") == (200, b"2"):
                break
            time.sleep(.2)
        else:
            raise TimeoutError("两个读后端未就绪")
        before = stats()
        with ThreadPoolExecutor(20) as pool:
            jobs = [pool.submit(read) for _ in range(20)]
            try:
                assert filled.wait(5), hits
                start = time.monotonic()
                code, _ = read()
                elapsed = round((time.monotonic() - start) * 1000)
                assert code == 503 and hits == 20, (code, hits)
            finally:
                release.set()
            assert all(job.result()[0] == 200 for job in jobs)
        assert read()[0] == 200 and hits == 21
        delta = proxy_delta(before, stats())["increments"]
        for name, value in dict(econ=1, hrsp_5xx=1, eresp=0, chkdown=0, wretr=0).items():
            assert delta[name] == value, delta
        print("PASS 代理队列耗尽，拒绝耗时毫秒", elapsed, "释放后恢复", delta)


if __name__ == "__main__":
    from edge_pod import Fixture, launch_router

    with ExitStack() as stack:
        db = Fixture(stack)
        launch_router(db, 19136, True)
        db.launch("nexus-local/jobs:current", "-B", "-c", "from edge_proxy_queue import exercise; exercise()",
                  opts=("--entrypoint", "python3", "-v", f"{Path('tests').resolve()}:/tests:ro", "-w", "/tests"))
