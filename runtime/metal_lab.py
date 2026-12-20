"""本机 MLX 合成算子实验。固定随机输入，不代表模型质量或跨机 PD 收益。"""
import argparse,io,json,math,multiprocessing as mp,statistics,time,tempfile
from datetime import datetime,timezone
from pathlib import Path
import mlx.core as mx

def sample(fn):
    start=time.perf_counter_ns()
    mx.eval(fn())
    return (time.perf_counter_ns()-start)/1e6

def stats(raw):
    if any(not math.isfinite(ms) or ms<=0 for ms in raw):
        raise ValueError("计时无效")
    return {"median_ms":round(statistics.median(raw),4),
            "p95_ms":round(sorted(raw)[math.ceil(.95*len(raw))-1],4),"raw_ms":raw}

def paired(plain,fast,n):
    # 同一输入交替先后顺序，减少频率变化和预热对单向对比的影响。
    a,b=[],[]
    for i in range(n+3):
        if i%2:x,y=sample(plain),sample(fast)
        else:y,x=sample(fast),sample(plain)
        if i>=3:
            a.append(x)
            b.append(y)
    return {"plain":stats(a),"fused":stats(b),
            "median_ratio":round(statistics.median(x/y for x,y in zip(a,b)),4),
            "fused_faster":sum(y<x for x,y in zip(a,b))}

def measure(fn,n):
    raw=[]
    for i in range(n+3):
        ms=sample(fn)
        if i>=3:raw.append(ms)
    return stats(raw)

def error(x,ref):
    x=x.astype(mx.float32)
    ref=ref.astype(mx.float32)
    return float(mx.sqrt(mx.mean(mx.square(x-ref))/mx.mean(mx.square(ref))).item())

def decode(q,k,v):
    return mx.fast.scaled_dot_product_attention(q,k,v,scale=1/8)

def worker(pipe):
    while (batch:=pipe.recv_bytes()):
        tensors=mx.load(io.BytesIO(batch),format="npz")
        out=decode(**tensors)
        mx.eval(out)
        stream=io.BytesIO()
        mx.save(stream,out)
        pipe.send_bytes(stream.getvalue())

def publish(rows,target):
    # 控制面只接受小于 64 KiB 的完整 JSON。写入或校验失败时保留当前报告。
    raw=json.dumps(rows,allow_nan=False).encode()
    if len(raw)>=65536:raise ValueError("设备报告超过控制面上限")
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged=Path(tmp)/"report"
        staged.write_bytes(raw)
        staged.replace(target)

def run(n,save):
    if not mx.metal.is_available() or mx.default_device().type!=mx.gpu:
        raise RuntimeError("需要可用的 Metal GPU")
    mx.random.seed(17)
    def rand(*shape):return mx.random.normal(shape).astype(mx.float16)
    w=rand(2048,2048)
    x=rand(32,2048)
    base=x@w.T
    mx.eval(base)
    rows={"measured_at":datetime.now(timezone.utc).isoformat(),"samples":n,"device":str(mx.default_device()),"seed":17,"linear_shape":[32,2048,2048]}
    rows["fp16"]=dict(measure(lambda:x@w.T,n),weight_bytes=w.nbytes)
    for bits in (8,4):
        params=mx.quantize(w,group_size=64,bits=bits)
        def linear():return mx.quantized_matmul(x,*params,group_size=64,bits=bits)
        deviation=error(linear(),base)
        rows["q"+str(bits)]=dict(measure(linear,n),weight_bytes=sum(a.nbytes for a in params),
            relative_rmse=deviation,within_threshold=deviation<=0.12)
    k,v=rand(1,8,1024,64),rand(1,8,1024,64)
    q=rand(1,8,1,64)
    # 真实 MLX 张量跨进程传输，包含序列化和返回开销。两进程共用一块 Metal 设备。
    left,right=mp.get_context("spawn").Pipe()
    proc=mp.get_context("spawn").Process(target=worker,args=(right,))
    proc.start()
    right.close()
    def offload():
        buf=io.BytesIO()
        mx.savez(buf,k=k,v=v,q=q)
        left.send_bytes(buf.getvalue())
        if not left.poll(30):raise TimeoutError("decode")
        return mx.load(io.BytesIO(left.recv_bytes()),format="npy")
    try:
        reference=decode(q,k,v)
        rows["ipc_error"]=error(offload(),reference)
        if not rows["ipc_error"]<0.001:raise ValueError("跨进程解码误差超限")
        rows["kv_bytes"]=k.nbytes+v.nbytes
        rows["local_decode"]=measure(lambda:decode(q,k,v),n)
        rows["ipc_decode"]=measure(offload,n)
    finally:
        try:left.send_bytes(b"")
        except OSError:pass
        left.close()
        proc.join(5)
        if proc.is_alive():proc.terminate();proc.join()
    # 对照实验只改变注意力实现，显式同步确保测量包含设备执行时间。
    query=rand(1,8,512,64)
    def plain():return mx.softmax((query@k.swapaxes(-1,-2))/8,axis=-1)@v
    def fast():return decode(query,k,v)
    rows["attention_error"]=error(fast(),plain())
    if not rows["attention_error"]<0.02:raise ValueError("注意力误差超限")
    rows["plain"]=measure(plain,n)
    rows["fused"]=measure(fast,n)
    rows["rollback"]=measure(plain,n)
    rows["paired"]=paired(plain,fast,n)
    if save:publish(rows,Path(".local/metal.json"))
    def compact(value):
        return {k:compact(v) for k,v in value.items() if k!="raw_ms"} if isinstance(value,dict) else value
    print(json.dumps(compact(rows),ensure_ascii=False,allow_nan=False))

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples",type=int,default=12)
    parser.add_argument("--no-save",action="store_true",help="只打印本轮统计，保留现有控制台报告")
    args=parser.parse_args()
    if not 12<=args.samples<=100:parser.error("每组测量次数为 12 到 100")
    run(args.samples,not args.no_save)
