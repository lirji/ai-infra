"""生成分服务的只读设置，OpenAI 凭据由入口脚本走标准输入单独注入。"""
import base64,hashlib,hmac,os,secrets,shlex
from pathlib import Path
from urllib.parse import urlsplit
path=Path(".local/docker-secrets")
path.mkdir(mode=0o700,exist_ok=True)
path.chmod(0o700)
def save(name,value):
    target=path/name
    if target.exists() and target.read_text()==value:return
    tmp=path/(name+".new")
    tmp.write_text(value)
    tmp.chmod(0o444)
    tmp.replace(target)
def group(name,keys,**extra):
    values={k:os.environ[k] for k in keys.split()}
    values.update(extra)
    save(name,"".join(k+"="+shlex.quote(v)+"\n" for k,v in values.items()))
proxy=os.getenv("HTTPS_PROXY","")
if urlsplit(proxy).hostname in ("127.0.0.1","localhost"):
    proxy=proxy.replace("127.0.0.1","host.docker.internal").replace("localhost","host.docker.internal")
password=path/"cache-password"
if not password.exists():save("cache-password",secrets.token_hex(32))
redis=password.read_text()
save("db",os.environ["DB_PASSWORD"])
# 仅存放独立的池前端认证摘要，后端是本机回环数据库。
def verifier(password,salt):
    encode=lambda b:base64.b64encode(b).decode()
    salted=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,4096)
    sign=lambda label:hmac.digest(salted,label,"sha256")
    stored=hashlib.sha256(sign(b"Client Key")).digest()
    return "SCRAM-SHA-256$4096:"+encode(salt)+"$"+encode(stored)+":"+encode(sign(b"Server Key"))
if not (path/"pool-token").exists():save("pool-token",secrets.token_hex(32))
token=(path/"pool-token").read_text()
if not (path/"pool-monitor").exists():save("pool-monitor",secrets.token_hex(32))
def authline(user,password):
    salt=hashlib.sha256(("pgbouncer:"+password).encode()).digest()[:16]
    return f'"{user}" "{verifier(password,salt)}"\n'
save("pool-users",authline("nexus",token)+authline("pool_monitor",(path/"pool-monitor").read_text()))
save("grafana",os.environ["GRAFANA_PASSWORD"])
save("redis",f'bind 127.0.0.1\nport 46379\nrequirepass {redis}\nmaxmemory 96mb\nmaxmemory-policy allkeys-lru\nsave ""\n')
# 与原工作区共享非敏感归属标记，首次并存时原工作区优先。
budget=Path(".local/budget")
initial=not budget.exists()
budget.mkdir(mode=0o755,exist_ok=True)
budget.chmod(0o755)
owner=budget/"owner"
if initial:
    try:
        with owner.open("x") as f:f.write("native\n")
    except FileExistsError:pass
owner.chmod(0o644)
if owner.read_text().strip() not in ("native","docker"):raise SystemExit("预算归属配置无效")
live=dict(NEXUS_LIVE="1",NEXUS_PROVIDER="openai")
group("gateway","DB_PASSWORD CONTROL_SERVICE_TOKEN NEXUS_WORKER_TOKEN",**live,
      NEXUS_OWNER_FILE="/budget/owner",NEXUS_WORKSPACE="docker",NEXUS_BATCH_STORE="postgres",NEXUS_EMBEDDINGS="1",NEXUS_REDIS_PASSWORD=redis,
      HTTPS_PROXY=proxy,NO_PROXY="127.0.0.1,localhost",GOMAXPROCS="2")
group("control","DB_PASSWORD CONTROL_SERVICE_TOKEN ADMIN_PASSWORD TEAM_PASSWORD",**live,NEXUS_OWNER_FILE="/budget/owner",NEXUS_WORKSPACE="docker",
      **{k:os.environ[k] for k in ("FINANCE_PASSWORD","VIEWER_PASSWORD") if os.getenv(k)})
group("worker","NEXUS_WORKER_TOKEN",NEXUS_COORDINATOR="http://127.0.0.1:19120",GOMAXPROCS="1")
group("billing","",DB_PASSWORD=token,NEXUS_POD="1",NEXUS_JOB_POOL="1")
group("quality","ADMIN_PASSWORD CONTROL_SERVICE_TOKEN",DB_PASSWORD=token,NEXUS_POD="1",NEXUS_JOB_POOL="1")
