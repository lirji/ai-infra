"""只管理本工作区启动并记录的本地前台服务。"""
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
  "worker1":[".local/gateway","worker","node-1"],
  "worker2":[".local/gateway","worker","node-2"],
  "console":["node","nexus-console/node_modules/vite/bin/vite.js","preview","nexus-console","--config","nexus-console/vite.config.ts"]
}
default=list(commands)
if os.getenv("NEXUS_LIVE")=="1" and sys.argv[1]!="stop":
    if os.getenv("NEXUS_PROVIDER")!="openai":raise RuntimeError("真实模式仅允许 OpenAI")
    default=[name for name in default if not name.startswith("mock")]
commands["operator"]=["python3","cluster/controller.py","--watch"]
for name in sys.argv[2:] or default:
    command=commands[name]
    path=root/".local"/(name+".pid")
    if path.exists():
        pid=int(path.read_text())
        proc=subprocess.run(["ps","-p",str(pid),"-o","command="],capture_output=True,text=True)
        if proc.returncode==0 and ((" ".join(command[1:]) in proc.stdout if len(command)>1 else command[0] in proc.stdout) or (name in ("edge","control") and str(root/".local"/(name+".jar")) in proc.stdout)):
            if sys.argv[1]=="start":
                continue
            os.kill(pid,15)
            for i in range(80):
                if subprocess.call(["ps","-p",str(pid)],stdout=subprocess.DEVNULL):
                    break
                time.sleep(.1)
            else:
                raise RuntimeError(name+" 仍在运行")
        path.unlink()
    if sys.argv[1]=="stop":
        continue
    env={k:os.environ[k] for k in ("PATH","HOME","JAVA_HOME","TMPDIR","LANG") if k in os.environ}
    for k in {"control":["ADMIN_PASSWORD","TEAM_PASSWORD","DB_PASSWORD","CONTROL_SERVICE_TOKEN"],"edge":["ADMIN_PASSWORD","TEAM_PASSWORD"],"gateway":["CONTROL_SERVICE_TOKEN","NEXUS_WORKER_TOKEN","DB_PASSWORD"],"worker1":["NEXUS_WORKER_TOKEN"],"worker2":["NEXUS_WORKER_TOKEN"]}.get(name,[]):
        env[k]=os.environ[k]
    if name in ("control","edge"):
        for key in ("VIEWER_PASSWORD","FINANCE_PASSWORD"):
            if os.getenv(key):env[key]=os.environ[key]
    if name=="gateway":env["NEXUS_BATCH_STORE"]=os.getenv("NEXUS_BATCH_STORE","local")
    if name=="gateway" and os.getenv("NEXUS_EMBEDDINGS")=="1":env["NEXUS_EMBEDDINGS"]="1"
    if name in ("control","gateway") and os.getenv("NEXUS_LIVE")=="1":env["NEXUS_LIVE"]="1"
    provider=os.getenv("NEXUS_PROVIDER","mock")
    if name in ("control","gateway") and provider!="mock":
        if provider not in ("openai","bailian","ollama","vllm","sglang"):
            raise ValueError("未支持的渠道")
        env["NEXUS_PROVIDER"]=provider
        if name=="gateway" and provider in ("openai","bailian"):
            names=["OPENAI_API_KEY"] if provider=="openai" else ["DASHSCOPE_API_KEY","BAILIAN_BASE_URL"]
            for k in names:
                env[k]=os.environ[k]
            for k in ("HTTPS_PROXY","NO_PROXY"):
                if k in os.environ:
                    env[k]=os.environ[k]
    if name in ("edge","control"):
        # 运行中的 JVM 延迟读取依赖，不能让后续 Maven 打包覆盖当前 JAR。
        target=root/".local"/(name+".jar")
        shutil.copyfile(command[-1],target)
        command=[*command[:-1],str(target)]
    with open(root/".local"/(name+".log"),"ab") as out:
        proc=subprocess.Popen(command,env=env,start_new_session=True,stdin=subprocess.DEVNULL,stdout=out,stderr=out)
        path.write_text(str(proc.pid))
        print(name,proc.pid)
