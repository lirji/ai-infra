"""只管理本工作区启动并记录的本地前台服务。"""
import urllib.request,shlex
from service_identity import inspect_service, lifecycle_lock, prepare, register
import os,sys,subprocess,pathlib,time,shutil
root=pathlib.Path(__file__).resolve().parents[1]
os.chdir(root)
commands={
  "control":["java","-Xmx256m","-jar","control/target/control-1.0-SNAPSHOT.jar"],
  "edge":["java","-Xmx192m","-jar","edge/target/edge-1.0-SNAPSHOT.jar"],
  "mock":["python3","runtime/mock.py"],
  "mock2":["python3","runtime/mock.py","19107"],
  "mock3":["python3","runtime/mock.py","19108"],
  "gateway":[".local/gateway"],
  "peer":[".local/gateway"],
  "ingress":[".local/gateway","ingress"],
  "worker1":[".local/gateway","worker","node-1"],
  "worker2":[".local/gateway","worker","node-2"],
  "quality":["python3","tests/quality_gate.py","--watch"],
  "billing":["python3","scripts/billing.py","--watch"],
  "console":["node","nexus-console/node_modules/vite/bin/vite.js","preview","nexus-console","--config","nexus-console/vite.config.ts"]
}
if len(sys.argv)<2 or sys.argv[1] not in ("start","stop","restart","check"):
    raise SystemExit("指定 start、stop、restart 或 check 及服务名")
action=sys.argv[1]
live=os.getenv("NEXUS_LIVE")=="1"
default=list(commands)
if not live and action!="stop":default=[x for x in default if x not in ("peer","ingress","billing","quality")]
if live and action not in ("stop","check"):
    if os.getenv("NEXUS_PROVIDER")!="openai":raise RuntimeError("真实模式仅允许 OpenAI")
    default=[name for name in default if not name.startswith("mock")]
commands["standby-control"]=commands["control"]
# 短时预热只由换版命令点名启动，常规启动列表不包含它。
commands["warm-edge"]=commands["edge"]
commands["soak"]=["python3","-u","scripts/soak.py"]
if action=="stop":default.append("soak")
commands["operator"]=["python3","cluster/controller.py","--watch"]
# 单独重启服务时也必须保留已选定的真实工作区配置，校验先于停止进程。
targets=sys.argv[2:] or default
if set(targets)-commands.keys() or len(targets)!=len(set(targets)):
    raise SystemExit("未知或重复的服务名")
local=root/".local"
if action=="check":
    for name in targets:
        if not inspect_service(local/(name+".pid"),commands[name])[1]:
            raise SystemExit(name+" 未运行")
        print(name,"ok")
    raise SystemExit(0)
if action!="stop" and (root/".local/openai-profile").exists() and not live and set(targets)&{"control","standby-control","edge","warm-edge","gateway","peer","console","mock","mock2","mock3"}:
    raise RuntimeError("真实工作区请使用 scripts/nexus restart，禁止降级启动")
# 日常控制面使用独立身份包。重启前验证配置，避免错误时先停掉正在运行的实例。
sso=root/".local/nexus-sso"
identity={}
if live and action!="stop" and (sso/"enabled").exists() and set(targets)&{"control","standby-control"}:
    identity=dict(line.split("=",1) for line in (sso/"native.env").read_text().splitlines())
    admin=sso/"platform.env"
    if admin.exists():
        key,value=admin.read_text().strip().split("=",1)
        if key!="NEXUS_AUTH_LOCAL_ADMIN":raise RuntimeError("本机管理员配置无效")
        identity[key]=value
    if identity.get("NEXUS_OIDC_MODE")!="auth-platform-local" or not (sso/"control.jar").is_file() or not all(
            key.startswith(("NEXUS_AUTH_","NEXUS_OIDC_")) for key in identity):
        raise RuntimeError("日常身份配置或控制面包不完整")
def run(task,name):
    command=commands[name]
    path=local/(name+".pid")
    if not prepare(path,command,task):
        return
    env={k:os.environ[k] for k in ("PATH","HOME","JAVA_HOME","TMPDIR","LANG") if k in os.environ}
    role="gateway" if name=="peer" else "control" if name=="standby-control" else name
    if name=="warm-edge":
        role="edge"
        env["SERVER_PORT"]="19140"
    if name=="standby-control":
        env["SERVER_PORT"]="19141"
        env["SPRING_DATASOURCE_HIKARI_MINIMUM_IDLE"]="1"
    if live and name!="warm-edge" and role in ("edge","gateway"):
        env["NEXUS_ROLLING_FILE"]=str(root/".local"/"standby.active")
    if not live and role=="gateway" and os.getenv("NEXUS_LOCAL_STANDBY") in ("vllm","sglang"):
        env["NEXUS_LOCAL_STANDBY"]=os.environ["NEXUS_LOCAL_STANDBY"]
    for k in {"quality":["DB_PASSWORD","ADMIN_PASSWORD","CONTROL_SERVICE_TOKEN"],"billing":["DB_PASSWORD"],"control":["ADMIN_PASSWORD","TEAM_PASSWORD","DB_PASSWORD","CONTROL_SERVICE_TOKEN"],"gateway":["CONTROL_SERVICE_TOKEN","NEXUS_WORKER_TOKEN","DB_PASSWORD"],"worker1":["NEXUS_WORKER_TOKEN"],"worker2":["NEXUS_WORKER_TOKEN"]}.get(role,[]):
        env[k]=os.environ[k]
    if name=="billing":
        for key in ("NEXUS_INVOICE_URL","NEXUS_INVOICE_TOKEN"):
            if os.getenv(key):env[key]=os.environ[key]
    if role=="control":
        for key in ("VIEWER_PASSWORD","FINANCE_PASSWORD","NEXUS_OIDC_ISSUER","NEXUS_OIDC_CLIENT","NEXUS_OIDC_AUDIENCE","NEXUS_OIDC_GROUP","NEXUS_OIDC_SCOPE"):
            if os.getenv(key):env[key]=os.environ[key]
    if role=="control" and identity:
        env.update(identity)
        command=[*command[:-1],str(sso/"control.jar")]
    if role=="gateway":env["NEXUS_BATCH_STORE"]=os.getenv("NEXUS_BATCH_STORE","local")
    if role=="gateway" and os.getenv("NEXUS_EMBEDDINGS")=="1":env["NEXUS_EMBEDDINGS"]="1"
    if role in ("control","gateway") and os.getenv("NEXUS_LIVE")=="1":env["NEXUS_LIVE"]="1"
    provider=os.getenv("NEXUS_PROVIDER","mock")
    if role in ("control","gateway") and provider!="mock":
        if provider not in ("openai","bailian","ollama","vllm","sglang","deepseek","gemini","anthropic"):
            raise ValueError("未支持的渠道")
        env["NEXUS_PROVIDER"]=provider
        if provider in ("deepseek","gemini","anthropic"):
            prefix=provider.upper()
            env[prefix+"_MODEL"]=os.environ[prefix+"_MODEL"]
            if role=="gateway":
                for suffix in ("_API_KEY","_API_KEY_2","_API_KEY_3"):
                    if os.getenv(prefix+suffix):env[prefix+suffix]=os.environ[prefix+suffix]
        if role=="gateway" and provider in ("openai","bailian"):
            names=["OPENAI_API_KEY"] if provider=="openai" else ["DASHSCOPE_API_KEY","BAILIAN_BASE_URL"]
            for k in names:
                env[k]=os.environ[k]
            for k in ("HTTPS_PROXY","NO_PROXY"):
                if k in os.environ:
                    env[k]=os.environ[k]
    if live and role in ("gateway","control"):
        owner=root/".local/budget/owner"
        if not owner.parent.exists():
            owner.parent.mkdir(mode=0o755,exist_ok=True)
            try:
                with owner.open("x") as f:f.write("native\n")
            except FileExistsError:pass
        if role=="gateway" and owner.read_text().strip()!="native":
            raise RuntimeError("原生实例无付费调用权，拒绝启动可能尚未升级的网关")
        env.update(NEXUS_WORKSPACE="native",NEXUS_OWNER_FILE=str(owner))
    if live and role=="gateway":
        env["NEXUS_BATCH_STORE"]="postgres"
        if name=="peer":env["NEXUS_SECONDARY"]="1"
        # 只传网关所需的共享缓存口令，配置缺失时仅使用 L1 与向量层。
        config=root.parent/"LLM/dev-infra/.env"
        if os.getenv("NEXUS_REDIS_PASSWORD"):env["NEXUS_REDIS_PASSWORD"]=os.environ["NEXUS_REDIS_PASSWORD"]
        elif config.exists():
            for line in config.read_text().splitlines():
                if line.startswith("REDIS7_PASSWORD="):
                    value=shlex.split(line.split("=",1)[1],comments=True)
                    if len(value)==1:env["NEXUS_REDIS_PASSWORD"]=value[0]
        for _ in range(100):
            try:
                urllib.request.urlopen("http://127.0.0.1:19101/actuator/health",timeout=1).close()
                break
            except OSError:time.sleep(.3)
        else:raise RuntimeError("控制面迁移未就绪")
        if name=="gateway":subprocess.run([".local/gateway","transfer"],env=env,check=True)
    if live and name.startswith("worker"):env["NEXUS_COORDINATOR"]="http://127.0.0.1:19120"
    if live and name=="console":
        env["NEXUS_LIVE"]="1"
        env["NEXUS_EDGE_HANDOFF"]=str(local/"warm-edge")
    if role in ("edge","control"):
        # 运行中的 JVM 延迟读取依赖，不能让后续 Maven 打包覆盖当前 JAR。
        target=root/".local"/(name+".jar")
        shutil.copyfile(command[-1],target)
        command=[*command[:-1],str(target)]
    # 运行输出直接交给空设备，不在磁盘创建或截断日志。账本、审计和监控指标走原有独立通道。
    proc=subprocess.Popen(command,env=env,start_new_session=True,stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    register(path,commands[name],proc,"NEXUS_ROLLING_FILE" in env)
    print(name,proc.pid)


# 先检查整组，再执行停止或启动。滚动期间预先停止入口和领取进程，不递归调用同一把锁。
with lifecycle_lock(local):
    for name in targets:
        inspect_service(local/(name+".pid"),commands[name])
    if live and action=="restart" and not sys.argv[2:]:
        for name in ("ingress","worker1","worker2","peer","gateway"):
            run("stop",name)
    for name in targets:
        run(action,name)
