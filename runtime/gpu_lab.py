"""隔离的自托管基准。只访问本机固定端口，默认只打印计划，不下载模型。"""
import argparse,hashlib,json,math,os,pathlib,shlex,shutil,statistics,subprocess,time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import socket,threading
if __package__:
    from .compare_gpu import devices
else:
    from compare_gpu import devices

REQUEST_SECONDS=90
MAX_STREAM=1024*1024

PORTS={"vllm":19112,"sglang":19113,"pd":19114,"mock":19103}
DATA=[("Return just the number. What is 7+5?","12"),
      ("Return just the number. What is 9-4?","5"),
      ("Return just the number. What is 3*7?","21")]
def command(engine,path,tp,pp):
    if engine=="vllm":
        return ["vllm","serve",path,"--host","127.0.0.1","--port",str(PORTS[engine]),
         "--served-model-name","nexus-chat","--tensor-parallel-size",str(tp),"--pipeline-parallel-size",str(pp),
         "--enable-prefix-caching"]
    if engine=="sglang" and pp==1:
        return ["python3","-m","sglang.launch_server","--model-path",path,
          "--tp",str(tp),"--served-model-name","nexus-chat","--host","127.0.0.1","--port",str(PORTS[engine])]
    raise ValueError("当前组合仅支持已有服务或需要另配引擎拓扑")

def digest(folder):
    # 覆盖实际权重和分词器，不以同名目录代替制品身份。
    root=pathlib.Path(folder).resolve(strict=True)
    paths=sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in (".safetensors",".bin",".json",".model",".gguf"))
    if not any(p.suffix in (".safetensors",".bin",".gguf") for p in paths):
        raise ValueError("缺少本地权重")
    h=hashlib.sha256()
    for p in paths:
        h.update(str(p.relative_to(root)).encode()+b"\0")
        with p.open("rb") as f:h.update(hashlib.file_digest(f,"sha256").digest())
    return h.hexdigest()

def gpu_state():
    if not shutil.which("nvidia-smi"):return None
    return subprocess.check_output(["nvidia-smi","--query-gpu=index,name,memory.used,memory.total,utilization.gpu,driver_version",
        "--format=csv,noheader,nounits"],timeout=8,text=True).splitlines()

def infer(engine,i):
    task,answer=DATA[i%len(DATA)]
    prefix=("This is a deterministic test. Output a single number. "*30 if i%2==0 else "")
    body=dict(model="nexus-chat",messages=[dict(role="user",content=prefix+task)],temperature=0,max_tokens=32,
              stream=True,stream_options={"include_usage":True})
    start=time.perf_counter()
    # 直连固定回环端口。绝对截止时间同时约束慢响应头和持续空心跳，拒绝跳转。
    conn=HTTPConnection("127.0.0.1",PORTS[engine],timeout=REQUEST_SECONDS)
    conn.connect()
    sock=conn.sock
    def expire():
        try:sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
    timer=threading.Timer(REQUEST_SECONDS,expire)
    timer.start()
    first=None
    result=""
    usage={}
    done=False
    response=None
    try:
        conn.request("POST","/v1/chat/completions",json.dumps(body).encode(),{"Content-Type":"application/json"})
        response=conn.getresponse()
        if response.status!=200:raise RuntimeError(f"引擎响应 HTTP {response.status}")
        left=MAX_STREAM
        while True:
            line=response.readline(min(65537,left+1))
            if time.perf_counter()-start>=REQUEST_SECONDS:raise TimeoutError("推理流超时")
            if not line:break
            left-=len(line)
            if len(line)>65536 or left<0:raise ValueError("推理流超限")
            if not line.startswith(b"data:"):continue
            raw=line[5:].strip()
            if raw==b"[DONE]":
                done=True
                break
            chunk=json.loads(raw)
            if chunk.get("usage"):usage=chunk["usage"]
            if chunk.get("choices"):
                part=chunk["choices"][0]["delta"].get("content") or ""
                if part and first is None:first=(time.perf_counter()-start)*1000
                result+=part
    finally:
        timer.cancel()
        if response is not None:response.close()
        conn.close()
    if not done or first is None:raise RuntimeError("缺少文本或正常结束标记")
    return dict(index=i,first_ms=first,total_ms=(time.perf_counter()-start)*1000,correct=result.strip()==answer,
          tokens=usage.get("completion_tokens"),prefix=i%2==0)

def run(engine,n,parallel):
    infer(engine,0)
    started=time.perf_counter()
    with ThreadPoolExecutor(parallel) as pool:
        raw=list(pool.map(lambda i:infer(engine,i),range(n)))
    seconds=time.perf_counter()-started
    elapsed=sorted(x["total_ms"] for x in raw)
    return dict(raw=raw,rps=n/seconds,p95_ms=elapsed[math.ceil(.95*n)-1],
      median_first_ms=statistics.median(x["first_ms"] for x in raw),quality=sum(x["correct"] for x in raw)/n)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("action",choices=["plan","serve","measure"])
    ap.add_argument("engine",choices=PORTS)
    ap.add_argument("--model",default="/models/model")
    ap.add_argument("--tp",default=1,type=int,choices=range(1,17))
    ap.add_argument("--pp",default=1,type=int,choices=range(1,17))
    ap.add_argument("--parallel",default=2,type=int,choices=range(1,9))
    ap.add_argument("--samples",default=12,type=int,choices=range(3,121))
    ap.add_argument("--precision",default="checkpoint")
    ap.add_argument("--engine-version",default="unknown")
    ap.add_argument("--kv-bytes",type=int)
    args=ap.parse_args()
    if args.action=="plan":
        print(shlex.join(command(args.engine,args.model,args.tp,args.pp)))
        return
    mock=args.engine=="mock"
    if args.kv_bytes is not None and args.kv_bytes<=0:ap.error("KV 缓存容量必须为正")
    before=None if mock else gpu_state()
    if not mock and not before:raise SystemExit("未发现 NVIDIA 设备，未启动或压测")
    if not mock and len(devices(before))<args.tp*args.pp:raise SystemExit("并行规模超出本机设备数")
    fingerprint="synthetic" if mock else digest(args.model)
    if args.action=="serve":
        cmd=command(args.engine,str(pathlib.Path(args.model).resolve()),args.tp,args.pp)
        os.execvp(cmd[0],cmd)
    report=dict(engine=args.engine,artifact=fingerprint,tp=args.tp,pp=args.pp,parallel=args.parallel,
        precision=args.precision,engine_version=args.engine_version,kv_bytes=args.kv_bytes,
        dataset="arithmetic-prefix-v1",before=before)
    report.update(run(args.engine,args.samples,args.parallel))
    report["after"]=None if mock else gpu_state()
    if not mock and devices(report["after"])!=devices(before):raise SystemExit("测量期间显卡或驱动发生变化")
    report["quality_gate"]=not mock and report["quality"]>=0.95
    folder=pathlib.Path(".local")/("simulation" if mock else "hardware")
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/f"{args.engine}-{time.time_ns()}.json"
    target.write_text(json.dumps(report,indent=2))
    print(target,"quality_gate",report["quality_gate"],"p95_ms",report["p95_ms"])
if __name__=="__main__":main()
