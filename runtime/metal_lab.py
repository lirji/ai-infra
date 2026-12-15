"""本机 MLX 合成算子实验。固定随机输入，不代表模型质量或跨机 PD 收益。"""
import io,json,math,multiprocessing as mp,statistics,time
from pathlib import Path
import mlx.core as mx

def measure(fn,n=12):
    raw=[]
    for i in range(n+3):
        start=time.perf_counter_ns()
        out=fn()
        mx.eval(out)
        if i>=3:raw.append((time.perf_counter_ns()-start)/1e6)
    return {"median_ms":round(statistics.median(raw),4),"raw_ms":raw}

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

def run():
    assert mx.metal.is_available()
    mx.random.seed(17)
    def rand(*shape):return mx.random.normal(shape).astype(mx.float16)
    w=rand(2048,2048)
    x=rand(32,2048)
    base=x@w.T
    mx.eval(base)
    rows={"device":str(mx.default_device()),"seed":17,"linear_shape":[32,2048,2048]}
    rows["fp16"]=dict(measure(lambda:x@w.T),weight_bytes=w.nbytes)
    for bits in (8,4):
        params=mx.quantize(w,group_size=64,bits=bits)
        def linear():return mx.quantized_matmul(x,*params,group_size=64,bits=bits)
        deviation=error(linear(),base)
        rows["q"+str(bits)]=dict(measure(linear),weight_bytes=sum(a.nbytes for a in params),
            relative_rmse=deviation,within_threshold=deviation<=0.12)
    k,v=rand(1,8,1024,64),rand(1,8,1024,64)
    q=rand(1,8,1,64)
    # 真实 MLX 张量跨进程传输，包含序列化和返回开销。两进程共用一块 Metal 设备。
    left,right=mp.get_context("spawn").Pipe()
    proc=mp.get_context("spawn").Process(target=worker,args=(right,))
    proc.start()
    def offload():
        buf=io.BytesIO()
        mx.savez(buf,k=k,v=v,q=q)
        left.send_bytes(buf.getvalue())
        if not left.poll(30):raise TimeoutError("decode")
        return mx.load(io.BytesIO(left.recv_bytes()),format="npy")
    try:
        reference=decode(q,k,v)
        assert error(offload(),reference)<0.001
        rows["kv_bytes"]=k.nbytes+v.nbytes
        rows["local_decode"]=measure(lambda:decode(q,k,v))
        rows["ipc_decode"]=measure(offload)
    finally:
        left.send_bytes(b"")
        proc.join(5)
        if proc.is_alive():proc.terminate();proc.join()
    # 对照实验只改变注意力实现，显式同步确保测量包含设备执行时间。
    query=rand(1,8,512,64)
    def plain():return mx.softmax((query@k.swapaxes(-1,-2))/8,axis=-1)@v
    def fast():return decode(query,k,v)
    rows["attention_error"]=error(fast(),plain())
    assert rows["attention_error"]<0.02
    rows["plain"]=measure(plain)
    rows["fused"]=measure(fast)
    rows["rollback"]=measure(plain)
    Path(".local").mkdir(exist_ok=True)
    Path(".local/metal.json").write_text(json.dumps(rows,indent=2))
    for k,v in rows.items():print(k,{a:b for a,b in v.items() if a!="raw_ms"} if isinstance(v,dict) else v)

if __name__=="__main__":run()
