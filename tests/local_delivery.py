"""通过临时控制面和本机一次性收件服务验证交接、签名、失败恢复和去重。"""
import tempfile,threading,secrets,json,hmac,hashlib,os,sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import ops_local as ops
from private_database import isolated
import check

def delivery(base):
    api=ops.project_api(int(base.rsplit(":",1)[1]),1)
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        with ops.locked(folder):
            first=ops.distribute(api,folder,"sample",None)
            nxt=ops.distribute(api,folder,"sample",None)
            assert not first["pending"] and nxt["pending"] and first["id"]!=nxt["id"]
            assert Path(nxt["file"]).stat().st_mode&0o077==0
            assert json.loads(Path(nxt["file"]).read_bytes())["id"]==nxt["id"]
            try:ops.distribute(api,folder,"sample",None)
            except RuntimeError:pass
            else:raise AssertionError("交接未确认时不应重复签发")
            ops.distribute(api,folder,"sample",nxt["id"])
            keys=api("")["keys"]
            assert next(k for k in keys if k["id"]==first["id"])["replaced_by"]==nxt["id"]
            for item in keys:api("/keys/"+item["id"]+"/revoke",{})
            check.wait(lambda:len(api("/governance/events")["recent"])>=5)
            attempts=[]
            key=os.environ["NEXUS_WEBHOOK_SECRET"]=secrets.token_hex(32)
            class Sink(BaseHTTPRequestHandler):
                def log_message(self,*args):pass
                def do_POST(self):
                    raw=self.rfile.read(int(self.headers["Content-Length"]))
                    mac=hmac.new(key.encode(),self.headers["X-Nexus-Time"].encode()+b"."+raw,hashlib.sha256).hexdigest()
                    assert hmac.compare_digest(mac,self.headers["X-Nexus-Signature"])
                    assert set(json.loads(raw))=={"id","topic","created"}
                    attempts.append(self.headers["Idempotency-Key"])
                    self.send_response(503 if len(attempts)==1 else 204)
                    self.end_headers()
            with HTTPServer(("127.0.0.1",0),Sink) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                def send():return ops.notify(api,folder,server.server_port,1,"test")
                try:
                    try:send()
                    except RuntimeError as e:assert str(e)=="HTTP 503"
                    else:raise AssertionError("失败不可标记已发送")
                    assert send()["sent"]>=5 and send()["sent"]==0 and attempts[0]==attempts[1]
                finally:server.shutdown();thread.join()
    print("PASS 私有目录原子交接，待确认保护，签名通知 503 后重试及成功去重")

if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):os.environ[name+"_PASSWORD"]=secrets.token_hex(22)
    os.environ.setdefault("NEXUS_TEST_PG_BIN",os.path.abspath(".local/private-pg/package/native/bin"))
    isolated(delivery,{"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2"})
