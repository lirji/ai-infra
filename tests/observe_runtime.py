"""通过真实入口和 Grafana 数据源验证禁用日志及双链路关联，探针不携带调用凭据。"""
import base64
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request


def fetch(url, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=4) as response:
        return json.load(response)


def probe():
    try:
        fetch("http://127.0.0.1:19220/v1/models?check=privacy_probe")
    except urllib.error.HTTPError as exc:
        assert exc.code == 401
        trace, request = exc.headers["X-Trace-Id"], exc.headers["X-Request-Id"]
        assert re.fullmatch("[0-9a-f]{32}",trace) and re.fullmatch("[0-9a-f-]{36}",request)
        return trace, request
    raise AssertionError("未认证请求意外成功")


def verify(fallback=False):
    trace, request = probe()
    auth = {"Authorization":"Basic "+base64.b64encode(("admin:"+os.environ["GRAFANA_PASSWORD"]).encode()).decode()}
    base = "http://127.0.0.1:19206/api/datasources/"
    if not fallback:
        sources=fetch(base,auth)
        assert not any(item["uid"]=="nexus-loki" for item in sources)
        assert any(item["uid"]=="nexus-tempo" for item in sources)
    for _ in range(20):
        time.sleep(1)
        try:
            spans = fetch("http://127.0.0.1:19215/api/traces/"+trace)["data"]
            if not spans:
                continue
            if fallback:
                print("Jaeger fallback verified",trace)
                return
            data = fetch(base+"proxy/uid/nexus-tempo/api/traces/"+trace,{**auth,"Accept":"application/json"})
            assert "privacy_probe" not in json.dumps(data)
            assert any(span["name"]=="gateway.request" and
                       any(a["key"]=="request.id" and a["value"]["stringValue"]==request
                           for a in span["attributes"])
                       for batch in data["batches"] for scope in batch["scopeSpans"] for span in scope["spans"])
            print("Grafana Tempo + Jaeger, no Loki",trace)
            return
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
    raise AssertionError("关联记录超时")


if __name__=="__main__" and Path(".local/observe").exists():
    verify()
