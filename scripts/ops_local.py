"""仅回环连接的项目运维工具。默认只读，密钥发布、通知和归档确认需显式选择。"""
import argparse,base64,contextlib,fcntl,hashlib,hmac,http.client,json,os,pathlib,re,secrets,socket,subprocess,tempfile,time,uuid

def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()

def call(port,path,payload=None,headers=None,timeout=10):
    # 不读取代理，不跟随重定向，任何错误均不回显正文或凭据。
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=timeout)
    try:
        conn.request("GET" if payload is None else "POST",path,payload,{"Content-Type":"application/json",**(headers or {})})
        reply=conn.getresponse()
        if reply.status//100!=2:raise RuntimeError(f"HTTP {reply.status}")
        raw=reply.read(2**20+1)
        if len(raw)>2**20:raise RuntimeError("响应超限")
        return raw
    finally:conn.close()

def project_api(port,project):
    auth=base64.b64encode(("admin:"+os.environ["ADMIN_PASSWORD"]).encode()).decode()
    def api(path,body=None):
        data=call(port,f"/admin/v1/projects/{project}"+path,None if body is None else encode(body),
            {"Authorization":"Basic "+auth,"X-Nexus":"console"})
        return json.loads(data) if data else None
    return api

def atomic(path,data):
    fd,name=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name,path)
        parent=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(parent)
        finally:os.close(parent)
    finally:pathlib.Path(name).unlink(missing_ok=True)

@contextlib.contextmanager
def locked(folder):
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid!=os.getuid() or folder.stat().st_mode&0o077:
        raise RuntimeError("目录须为当前用户私有")
    with os.fdopen(os.open(folder/"lock",os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600),"w") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def distribute(api,folder,client,confirm):
    # 待确认标记先落盘。响应丢失时不自动补发，必须核对服务端签发历史。
    path=folder/"credential.json"
    pending=folder/"issuing.json"
    if pending.exists():raise RuntimeError("上次签发待核对，禁止重复创建")
    previous=json.loads(path.read_bytes()) if path.exists() else {}
    if confirm:
        if previous.get("id")!=confirm or not previous.get("previous"):raise ValueError("新密钥编号不匹配或无待交接项")
        old=previous["previous"]
        prior=next((k for k in api("")["keys"] if k["id"]==old),None)
        if not prior:raise RuntimeError("旧密钥不可见")
        if prior["active"] and prior.get("replaced_by")!=confirm:
            api("/keys/"+old+"/transition/"+confirm,{})
        previous.pop("previous")
        atomic(path,encode(previous))
        return {"confirmed":confirm}
    if previous.get("previous"):raise RuntimeError("等待客户端确认当前交接")
    label=client+"-"+secrets.token_hex(6)
    atomic(pending,encode({"label":label}))
    result=api("/keys",{"label":label,"hours":24})
    new={"id":str(uuid.UUID(result["id"])),"secret":result["secret"]}
    if previous:new["previous"]=previous["id"]
    atomic(path,encode(new))
    pending.unlink()
    return {"file":str(path),"id":new["id"],"pending":bool(previous)}

def archive(api,folder,days,confirm):
    if not confirm:
        data=api("/suite/archive?days="+str(days))
        body=encode(data)
        digest=hashlib.sha256(body).hexdigest()
        atomic(folder/(digest+".json"),body)
        return {"sha256":digest,"events":len(data["events"])}
    if not re.fullmatch("[0-9a-f]{64}",confirm):raise ValueError("摘要格式错误")
    body=(folder/(confirm+".json")).read_bytes()
    if hashlib.sha256(body).hexdigest()!=confirm:raise ValueError("归档校验失败")
    batch=json.loads(body)
    live=api("/suite/archive?days="+str(batch["days"]))
    if live!=batch or not live["events"]:raise ValueError("归档为空或批次已变化")
    return api("/suite/archive/prune",dict(days=batch["days"],workspace=batch["workspace"],sequences=[r["seq"] for r in batch["events"]]))

def notify(api,folder,port,project,workspace):
    key=os.environ["NEXUS_WEBHOOK_SECRET"].encode()
    if len(key)<32 or not 1024<=port<=65535:raise ValueError("签名密钥过短或端口不合法")
    path=folder/("sent-"+str(port)+".json")
    seen=json.loads(path.read_bytes()) if path.exists() else []
    sent=0
    rows=api("/governance/events")["recent"]
    for event in reversed(rows):
        identity=f"{workspace}/{project}/{event['seq']}"
        if identity in seen:continue
        body=encode(dict(id=identity,topic=event["topic"],created=event["created"]))
        stamp=str(int(time.time()))
        mac=hmac.new(key,stamp.encode()+b"."+body,hashlib.sha256).hexdigest()
        call(port,"/nexus/events",body,{"X-Nexus-Time":stamp,"X-Nexus-Signature":mac,"Idempotency-Key":identity},3)
        seen=(seen+[identity])[-500:]
        atomic(path,encode(seen))
        sent+=1
    return {"sent":sent,"window":len(rows)}

def summary(api):
    data=api("/suite/insights")
    totals={k:sum(r.get(k) or 0 for r in data["rows"] if r["kind"]=="model") for k in ("calls","faults","errors","tokens","missing")}
    totals["rollback"]=[{k:r[k] for k in ("revision","samples","failures","state")} for r in data["rollbacks"][:1]]
    totals["experience"]=[{k:r[k] for k in ("signal","remedy","outcome")} for r in api("/suite/knowledge")[:5]]
    return totals

def generate(snapshot):
    # 只加载已安装模型。子进程不继承管理口令、上游凭据或代理。
    home=pathlib.Path.home()
    if not (home/".ollama/models/manifests/registry.ollama.ai/library/qwen3/8b").is_file():
        raise RuntimeError("本地未安装 qwen3:8b")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    env={"HOME":str(home),"PATH":os.environ["PATH"],"OLLAMA_HOST":f"127.0.0.1:{port}","OLLAMA_NO_CLOUD":"1","OLLAMA_NUM_PARALLEL":"1"}
    proc=subprocess.Popen(["nice","-n","15","ollama","serve"],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if proc.poll()!=None:raise RuntimeError("本地模型服务退出")
            try:call(port,"/api/version");break
            except OSError:time.sleep(.1)
        else:raise RuntimeError("本地模型服务未就绪")
        prompt="基于以下本项目近七个自然日统计和最近回退记录，写中文运维简报。分事实、建议两项。faults为5xx，包含在errors内，missing是未计价笔数。回退样本与七天统计窗口独立，state是版本状态，failures是失败次数。无证据不推断原因，不声称已执行操作。150字内。"+encode(snapshot).decode()
        req=dict(model="qwen3:8b",think=False,stream=False,keep_alive=0,prompt=prompt,options=dict(temperature=0,num_ctx=2048,num_predict=256,num_gpu=0,num_thread=2))
        reply=json.loads(call(port,"/api/generate",encode(req),timeout=110))
        if not reply.get("done") or not reply.get("response"):raise RuntimeError("未取得完整简报")
        return reply["response"]
    finally:
        if proc.poll() is None:proc.terminate()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()

def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["summary","brief","archive","webhook","distribute"])
    parser.add_argument("--workspace",choices=["native","docker"],default="native")
    parser.add_argument("--project",type=int,required=True)
    parser.add_argument("--snapshot",type=pathlib.Path,help="在独立机器使用 summary 输出文件生成简报，不访问管理端")
    parser.add_argument("--days",type=int,choices=[30,90,180,365],default=90)
    parser.add_argument("--confirm")
    parser.add_argument("--client")
    parser.add_argument("--port",type=int)
    a=parser.parse_args()
    if a.project<1:parser.error("项目编号无效")
    if a.snapshot:
        if a.action!="brief":parser.error("--snapshot 仅用于 brief")
        with a.snapshot.open("rb") as source:
            raw=source.read(16385)
        if len(raw)>16384:raise ValueError("汇总文件过大")
        snapshot=json.loads(raw)
        if snapshot.get("project")!=a.project or snapshot.get("workspace")!=a.workspace:
            raise ValueError("汇总项目或工作区不符")
        print("离线模型生成，需人工复核\n"+generate(snapshot))
        return
    api=project_api(19104 if a.workspace=="native" else 19204,a.project)
    folder=pathlib.Path(__file__).resolve().parents[1]/".local"/"ops"/a.workspace/str(a.project)
    if a.action in ("summary","brief"):
        data=dict(summary(api),project=a.project,workspace=a.workspace,sampled=int(time.time()))
        print(encode(data).decode())
        if a.action=="brief":print("本地模型生成，需人工复核\n"+generate(data))
        return
    if a.action=="distribute":
        if not re.fullmatch("[a-zA-Z0-9_-]{1,24}",a.client or ""):parser.error("需要 --client 应用名")
        folder=folder/"clients"/a.client
    with locked(folder):
        if a.action=="distribute":result=distribute(api,folder,a.client,a.confirm)
        elif a.action=="archive":result=archive(api,folder,a.days,a.confirm)
        else:
            if not a.port:parser.error("需要 --port 本机接收端口")
            result=notify(api,folder,a.port,a.project,a.workspace)
    print(encode(result).decode())

if __name__=="__main__":main()
