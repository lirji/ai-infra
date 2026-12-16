"""只暴露归档健康度和空间指标，不暴露文件名或连接参数。"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import time


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/metrics":
            return self.send_error(404)
        bases = [p for p in Path(".").glob("base-*") if (p/"backup_manifest").exists()]
        latest = max((p.stat().st_mtime for p in bases), default=0)
        try:
            os.kill(int(Path("/tmp/receiver").read_text()),0)
            alive = 1
        except OSError:
            alive = 0
        stats = os.statvfs(".")
        result = (f"nexus_backup_age_seconds {int(time.time()-latest)}\n"
                  f"nexus_backup_receiver_alive {alive}\n"
                  f"nexus_backup_free_bytes {stats.f_bavail*stats.f_frsize}\n")
        self.send_response(200)
        self.send_header("Content-Type","text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(result.encode())


class LocalServer(HTTPServer):
    def get_request(self):
        client, addr = super().get_request()
        client.settimeout(3)
        return client, addr


LocalServer(("127.0.0.1",19340),Handler).serve_forever()
