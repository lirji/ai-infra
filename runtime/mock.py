"""仅本机可用的确定性对话引擎，特殊输入用于故障注入。"""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import threading,json,time,uuid,sys,os

lock=threading.Lock()
stats=dict(active=0,calls=0,cancelled=0)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,status,obj):
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(json.dumps(obj,ensure_ascii=False).encode())

    def do_GET(self):
        self.reply(200,stats)

    def do_POST(self):
        size=int(self.headers.get("Content-Length","0"))
        if not 0<size<=65536:
            return self.reply(413,{})
        body=json.loads(self.rfile.read(size))
        mode=body["messages"][-1]["content"]
        with lock:
            stats["calls"]+=1
            stats["active"]+=1
        try:
            if mode=="!429":
                return self.reply(429,{})
            if mode=="!timeout":
                time.sleep(4)
            pieces=["你好，","这里是 ","NexusAI"," 模拟引擎。","消息已通过","推理网关。"]
            if mode=="!slow":
                pieces=["片段"]*100
            pieces=pieces[:body.get("max_tokens",64)]
            info=dict(id="chatcmpl-"+uuid.uuid4().hex,model=body["model"],created=int(time.time()))
            usage=dict(prompt_tokens=8,completion_tokens=len(pieces),total_tokens=8+len(pieces))
            if not body.get("stream"):
                return self.reply(200,dict(**info,object="chat.completion",usage=usage,choices=[
                    dict(index=0,message=dict(role="assistant",content="".join(pieces)),finish_reason="stop")]))
            self.send_response(200)
            self.send_header("Content-Type","text/event-stream")
            self.end_headers()
            def emit(choices,**fields):
                data=dict(**info,object="chat.completion.chunk",choices=choices,**fields)
                raw=("data: "+json.dumps(data,ensure_ascii=False)+"\n\n").encode()
                split=next((i+1 for i,x in enumerate(raw) if x>=128),10)
                self.wfile.write(raw[:split])
                self.wfile.write(raw[split:])
            for i,piece in enumerate(pieces):
                emit([dict(index=0,delta={"content":piece},finish_reason=None)])
                if mode=="!eof":
                    return
                time.sleep(.12 if mode=="!slow" else .055)
            emit([dict(index=0,delta={},finish_reason="stop")])
            if mode!="!unknown":
                emit([],usage=usage)
            self.wfile.write(b"data: [DONE]\n\n")
        except (ConnectionError,BrokenPipeError):
            with lock:
                stats["cancelled"]+=1
        finally:
            with lock:
                stats["active"]-=1

if __name__=="__main__":
    ThreadingHTTPServer((os.getenv("MOCK_BIND","127.0.0.1"),int(sys.argv[1]) if len(sys.argv)>1 else 19103),Handler).serve_forever()
