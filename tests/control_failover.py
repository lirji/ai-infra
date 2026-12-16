"""本机 Docker 滚动重启演练。只在空闲工作区执行，不调用模型。"""
import argparse
import os
import subprocess
import time
import urllib.request

from docker_runtime import admin


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=12).strip()


def health(name):
    return docker("inspect", "-f", "{{.State.Health.Status}}", name)


def drill(routers=False):
    if docker("context", "show") != "desktop-linux" or not os.getenv("ADMIN_PASSWORD"):
        raise RuntimeError("需要本机 Docker Desktop 和控制台凭据")
    if not __debug__ or open(".local/budget/owner").read().strip() != "native":
        raise RuntimeError("仅在启用断言且 Docker 无付费调用权时允许演练")
    nodes = ["nexus-openai-control-1", "nexus-openai-control-peer-1"]
    if routers:
        nodes = ["nexus-openai-control-router-1", "nexus-openai-control-router-peer-1"]
    for node in nodes:
        assert all(health(n) == "healthy" for n in nodes)
        sql = """select (select count(*) from api_key where not revoked and expires>now())
            +(select count(*) from quality_job where state in ('queued','running'))
            +(select count(*) from batch_cipher where waiting>0 or worker is not null)"""
        if docker("exec", "nexus-openai-db-1", "psql", "-XAtc", sql) != "0":
            raise RuntimeError("存在活动密钥或任务，终止演练")
        policy = admin("/pulse")["policy"]
        assert policy["version"] == policy["ack"] > 0
        start = time.monotonic()
        process = subprocess.Popen(["docker", "restart", node], stdout=subprocess.DEVNULL)
        samples = 0
        recovered = None
        try:
            while time.monotonic() - start < 30:
                with urllib.request.urlopen("http://127.0.0.1:19220/ready", timeout=2) as response:
                    assert response.read().strip() == b"2"
                current = admin("/pulse")["policy"]
                assert current["version"] == current["ack"] == policy["version"]
                samples += 1
                if process.poll() == 0 and samples % 5 == 0 and health(node) == "healthy":
                    recovered = time.monotonic() - start
                    break
                time.sleep(.15)
        finally:
            process.wait(timeout=35)
        assert recovered and recovered <= 30 and current["seen"] != policy["seen"]
        print(node, "samples", samples, "healthy_seconds", round(recovered, 2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--routers", action="store_true")
    drill(parser.parse_args().routers)
