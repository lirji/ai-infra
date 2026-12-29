"""临时回环网关与本机模拟模型。整个实验不加载工作区环境，不产生日志以外的持久记录。"""
import argparse,concurrent.futures,contextlib,http.client,json,math,os,pathlib,queue,threading,subprocess,sys,tempfile,time
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'cluster'))
from worker_pool import target
from controller import desired
sys.path.insert(0,str(ROOT/"runtime"))
from mock import Handler
from http.server import HTTPServer

class ElasticModel(HTTPServer):
    """模拟上游按在途数调节真实服务线程。测试时钟放大 50 倍，不修改部署的冷却配置。"""
    request_queue_size=32
    def __init__(self,handler=Handler):
        super().__init__(("127.0.0.1",0),handler)
        self.jobs=queue.Queue(maxsize=24)
        self.condition=threading.Lock()
        self.active=self.peak=0
        self.workers=[]
        self.changed=0
        self.scale(1)
    def worker(self):
        while True:
            item=self.jobs.get()
            if item is None:return
            request,address=item
            try:
                request.settimeout(6)
                self.finish_request(request,address)
            except OSError:pass
            finally:
                self.shutdown_request(request)
                with self.condition:self.active-=1
    def scale(self,n):
        if n==len(self.workers):return
        if n<len(self.workers):
            # 仅在无在途请求时收缩，等待旧线程全部退出后重建最小池。
            if self.active:return
            for _ in self.workers:self.jobs.put(None)
            for thread in self.workers:thread.join()
            self.workers.clear()
        while len(self.workers)<n:
            thread=threading.Thread(target=self.worker,daemon=True)
            thread.start()
            self.workers.append(thread)
        self.changed=time.monotonic()*50
        self.peak=max(self.peak,n)
    def service_actions(self):
        with self.condition:
            self.scale(desired({"min":1,"max":3,"target":2},self.active,len(self.workers),self.changed,time.monotonic()*50))
    def process_request(self,request,address):
        with self.condition:
            if self.jobs.full():
                self.shutdown_request(request)
                return
            self.active+=1
            self.jobs.put_nowait((request,address))
    @property
    def count(self):
        with self.condition:return len(self.workers)


@contextlib.contextmanager
def sandbox(*, receipts=None, profiles=False, handler=Handler):
    env={"HOME":os.environ["HOME"],"PATH":str(ROOT/".local/go/bin")+":"+os.environ["PATH"],"GOMAXPROCS":"2","GOPROXY":"off"}
    with tempfile.TemporaryDirectory() as temp,contextlib.ExitStack() as cleanup:
        binary=temp+"/sandbox"
        subprocess.run(["go","test","-c","-o",binary,"."],cwd=ROOT/"gateway",env=env,check=True)
        model = None
        port = ""
        # 客服双跑使用纯内存响应，不启动通用模拟模型监听器。
        if receipts is None or profiles:
            model=cleanup.enter_context(ElasticModel(handler))
            port=str(model.server_port)
            service=threading.Thread(target=model.serve_forever,args=(.025,),daemon=True)
            service.start()
            def stop_model():
                model.shutdown()
                service.join()
                for _ in model.workers:model.jobs.put(None)
                for thread in model.workers:thread.join()
            cleanup.callback(stop_model)
        def stop(p):
            if p.poll() is None:p.terminate()
            p.wait(timeout=5)
        test = "TestBusinessReplay" if receipts is not None else "TestIsolatedSandbox"
        if profiles:
            test = "TestBusinessProfiles"
        proc=subprocess.Popen([binary,"-test.run","^"+test+"$","-test.v","-test.timeout=10m"],
            cwd=temp,env=dict(env,NEXUS_SANDBOX="1",NEXUS_MOCK_PORT=port),stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        cleanup.callback(stop,proc)
        for line in proc.stdout:
            if line.startswith("SANDBOX http://127.0.0.1:"):
                yield int(line.strip().rsplit(":",1)[1]),model
                output, _ = proc.communicate("stop\n",timeout=5)
                if proc.returncode:raise RuntimeError("沙箱异常退出")
                if receipts is not None:
                    receipts.extend(json.loads(row[8:]) for row in output.splitlines() if row.startswith("RECEIPT "))
                return
        raise RuntimeError("网关启动失败")

def chat_body(payload,capability=None):
    """聊天调用前按 UTF-8 字节和原网关能力校验，不截断用户、不自动重发。"""
    user=payload.get("user","")
    if not isinstance(user,str) or len(user.encode("utf-8"))>128:
        raise ValueError("user 最多允许 128 个 UTF-8 字节")
    if "max_tokens" in payload and "max_completion_tokens" in payload:
        raise ValueError("两种输出令牌限制不能同时提供")
    wanted=payload.get("max_tokens",payload.get("max_completion_tokens",128))
    body=json.dumps(payload,allow_nan=False,ensure_ascii=False).encode("utf-8")
    if type(wanted) is not int or not 1<=wanted<=4096:
        raise ValueError("输出令牌数量超出协议范围")
    if capability is not None:
        if capability["id"]!=payload["model"] or capability["task"]!="chat":
            raise ValueError("模型与能力记录不一致")
        if (wanted>capability["maxOutputTokens"] or len(body)>capability["maxBodyBytes"]
                or len(user.encode("utf-8"))>capability["maxUserBytes"]
                or (payload.get("stream") and not capability["stream"])
                or (payload.get("tools") and not capability["tools"])):
            raise ValueError("超出当前部署的可用能力")
    return body


def request(port,mode="hello",token="test",stream=True):
    before=time.monotonic()
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=8)
    try:
        body=chat_body(dict(model="nexus-chat",messages=[dict(role="user",content=mode)],max_tokens=16,stream=stream))
        conn.request("POST","/v1/chat/completions",body,{"Authorization":"Bearer "+token,"Content-Type":"application/json"})
        res=conn.getresponse()
        data=res.read()
        if res.status==200:
            if stream and not data.strip().endswith(b"data: [DONE]"):raise RuntimeError("流式响应不完整")
            if not stream and not json.loads(data)["choices"]:raise RuntimeError("缺少结果")
        return res.status,round((time.monotonic()-before)*1000)
    finally:conn.close()

def exercise(port,model):
    for mode,key,code in [("hello","wrong",401),("!429","test",429),("hello","test",200)]:
        result=request(port,mode,key,False)
        if result[0]!=code:raise RuntimeError((mode,code,result))
    workers=1
    # 使用部署控制器同一目标函数，在本机调整真实客户端执行线程。空闲阶段按观测次数加速。
    for size in (6,24,48,6):
        workers=target(size,workers,0)
        start=time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(workers) as pool:
            rows=list(pool.map(lambda _:request(port),range(size)))
        elapsed=time.monotonic()-start
        times=sorted(t for status,t in rows if status==200)
        print(json.dumps(dict(calls=size,workers=workers,model_slots=model.count,success=len(times),p95_ms=times[math.ceil(.95*len(times))-1] if times else None,rps=round(size/elapsed,2))),flush=True)
        if len(times)!=size:raise RuntimeError("存在失败请求")
    if workers!=8:raise RuntimeError("扩容不符")
    while workers>1:
        if target(0,workers,5)!=workers:raise RuntimeError("过早缩容")
        workers=target(0,workers,6)
    for _ in range(80):
        if model.count==1:break
        time.sleep(.03)
    if model.peak!=3 or model.count!=1:raise RuntimeError(("上游扩缩容异常",model.peak,model.count))
    print("PASS 模拟上游执行线程 1→3→1")
    print("PASS 401、429、恢复、SSE 完整性，空闲目标回到 1")
if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--serve",action="store_true",help="临时开放本机接口，回车结束，最长 5 分钟")
    args=ap.parse_args()
    with sandbox() as (port,model):
        if args.serve:
            import select
            print(f"http://127.0.0.1:{port}/v1/chat/completions · Bearer test · nexus-chat · 仅限模拟数据",flush=True)
            select.select([sys.stdin],[],[],300)
        else:exercise(port,model)
