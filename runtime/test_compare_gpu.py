import unittest
from compare_gpu import compare

class Comparison(unittest.TestCase):
    def test_compare(self):
        device=["0, test, 10, 100, 30, 1"]
        a=dict(engine="vllm",engine_version="1",before=device,after=device,artifact="a"*64,
               quality_gate=True,rps=2,dataset="test",tp=1,pp=1,parallel=2,precision="fp16",kv_bytes=2,
               raw=[dict(index=i,prefix=i%2==0,first_ms=i+1,total_ms=i+3,correct=True) for i in range(12)])
        b=dict(a,engine="sglang")
        self.assertEqual(compare(a,b)[0]["p95_ms"],14)
        for change in [dict(engine="mock"),dict(artifact="b"*64),dict(parallel=1),
                       dict(before=[]),dict(quality_gate=False),dict(after=["0, other, 10, 100, 30, 1"])]:
            with self.assertRaises(ValueError):compare(a,{**b,**change})

        for change in (dict(before=["broken"]),dict(before=device*2),dict(tp=2),dict(parallel=0),
                       dict(rps=True),dict(kv_bytes=-1),dict(quality_gate="false")):
            with self.assertRaises(ValueError):compare({**a,**change},{**b,**change})

    def test_stream(self):
        import gpu_lab as lab
        from unittest.mock import patch
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        import threading,time
        calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                # 读完 POST 后再关闭连接，避免未消费的请求体触发 RST 掩盖缺少 DONE 的断言。
                self.rfile.read(int(self.headers["Content-Length"]))
                rows,pause=tuple(chunks),delay
                calls.append(self.path)
                self.send_response(status)
                self.send_header("Location","/other")
                self.end_headers()
                try:
                    for row in rows:
                        self.wfile.write(row)
                        time.sleep(pause)
                except OSError:pass
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server, patch.dict(lab.PORTS,mock=server.server_port):
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                status,delay=200,0
                chunks=[b'data: {"choices":[{"delta":{"content":"12"}}]}\n',b"data: [DONE]\n"]
                self.assertTrue(lab.infer("mock",0)["correct"])
                chunks.pop()
                self.assertRaises(RuntimeError,lab.infer,"mock",0)
                chunks=[b"x"*65537]
                self.assertRaises(ValueError,lab.infer,"mock",0)
                chunks,delay=[b": heartbeat\n"]*100,0.02
                with patch.object(lab,"REQUEST_SECONDS",0.2):
                    self.assertRaises(TimeoutError,lab.infer,"mock",0)
                status,chunks=302,[]
                self.assertRaises(RuntimeError,lab.infer,"mock",0)
                self.assertEqual(calls,["/v1/chat/completions"]*5)
            finally:
                server.shutdown()
                worker.join()

if __name__=="__main__":unittest.main()
