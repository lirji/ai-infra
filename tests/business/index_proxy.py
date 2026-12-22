"""仅代理当前快照的查询。原始 JWT 仍交由知识服务验签，不提供写接口。"""
import http.client
import json
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path


class Entry(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        size=int(self.headers.get("Content-Length",0))
        if self.path!="/rag/query" or not 0<size<=65536:
            return self.send_error(400)
        token=self.headers.get("X-Internal-Token")
        if not token:
            return self.send_error(401)
        if not Path("/tmp/index.json").exists():
            return self.send_error(503)
        active=json.loads(Path("/tmp/index.json").read_text())["active"]
        body=json.loads(self.rfile.read(size))
        if body.get("category") not in (None,"",active["category"]):
            return self.send_error(403)
        scope=body.get("documentIds")
        if scope is not None and (not isinstance(scope,list) or len(scope)>500 or
                                  not all(isinstance(v,str) for v in scope)):
            return self.send_error(400)
        body.update(category=active["category"],documentIds=[v for v in active["ids"]
                    if scope is None or v in scope])
        conn=http.client.HTTPConnection("127.0.0.1",8084,timeout=15)
        try:
            conn.request("POST","/rag/query",json.dumps(body).encode(),
                         {"X-Internal-Token":token,"Content-Type":"application/json"})
            response=conn.getresponse()
            data=response.read()
            self.send_response(response.status)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(data)
        finally:
            conn.close()


ThreadingHTTPServer(("127.0.0.1",18084),Entry).serve_forever()
