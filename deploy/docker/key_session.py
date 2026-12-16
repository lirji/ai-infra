"""只为当前本地 Docker 会话恢复内存卷。进程退出或主机重启后须重新 up。"""
import local_vault
import os
import re
import secrets
import subprocess
import stat
import sys
import time
from pathlib import Path

SESSION = Path(".local/docker-key-session")
WRITE = """umask 077
tmp=$(mktemp /keys/next.XXXXXX)
trap 'rm -f "$tmp"' EXIT
cat > "$tmp"
test -s "$tmp"
chown 10001 "$tmp"
mv "$tmp" /keys/openai
"""

def docker(context, pod, script, payload=b""):
    return subprocess.run(
        ["docker", "--context", context, "exec", "-i", pod, "sh", "-ec", script],
        input=payload, timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ).returncode

def current(token):
    return SESSION.exists() and SESSION.read_text() == token

def read_agent(path):
    # 只接收当前用户私有的普通文件，拒绝符号链接、空内容和多行模板。
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
            raise ValueError("Vault Agent 文件须为本人所有且仅本人可读")
        value=f.read(4097)
        if len(value)>4096 or not re.fullmatch(rb"[!-~]+",value.strip()):
            raise ValueError("Vault Agent 输出须为单行密钥")
        return value.strip()

def watch(context, pod, token):
    # 固定上下文和完整容器 ID。更换实例后不会把密钥注入同名新容器。
    key = sys.stdin.buffer.read()
    if not key or not re.fullmatch("[a-f0-9]{64}", pod):
        raise SystemExit(1)
    source=os.getenv("NEXUS_VAULT_AGENT_FILE")
    vault=os.getenv("NEXUS_LOCAL_VAULT")=="1"
    while current(token):
        time.sleep(20)
        if not current(token):
            break
        try:
            if source or vault:
                try:
                    latest=local_vault.read_key() if vault else read_agent(source)
                except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError):
                    if current(token) and docker(context,pod,"rm -f /keys/openai")==0:
                        if key:print("凭据来源不可用，已暂停付费出口",flush=True)
                        key=b""
                    continue
                if latest!=key:
                    if current(token) and docker(context,pod,WRITE,latest)==0:
                        key=latest
                        print("已同步轮换凭据",flush=True)
                    continue
            if docker(context, pod, "test -d /keys && test ! -s /keys/openai") == 0 and current(token):
                if docker(context, pod, "test ! -s /keys/openai || exit 0\n"+WRITE, key) == 0:
                    print("已恢复当前会话的内存凭据",flush=True)
        except (OSError, subprocess.TimeoutExpired):
            continue

def start(pod):
    source=os.getenv("NEXUS_VAULT_AGENT_FILE")
    vault=local_vault.MARKER.exists()
    if vault and source:raise SystemExit("不能同时指定本机 Vault 与外部 Agent")
    key=local_vault.read_key() if vault else read_agent(source) if source else os.environ.pop("OPENAI_API_KEY","").encode()
    if not key: raise SystemExit("缺少 OpenAI 凭据")
    context = subprocess.check_output(["docker","context","show"],text=True).strip()
    endpoint = subprocess.check_output(["docker","context","inspect",context,
        "--format","{{.Endpoints.docker.Host}}"],text=True).strip()
    if vault and context!="desktop-linux":raise SystemExit("本机 Vault 限定 Docker Desktop")
    if not endpoint.startswith("unix://") or not re.fullmatch("[a-f0-9]{64}",pod):
        raise SystemExit("仅支持本机 Docker 会话")
    if docker(context,pod,WRITE,key)!=0:raise SystemExit("无法更新本机内存卷")
    token = secrets.token_hex(16)
    SESSION.write_text(token)
    env = {k:os.environ[k] for k in ("HOME","PATH","DOCKER_CONFIG","TMPDIR") if k in os.environ}
    if vault:env["NEXUS_LOCAL_VAULT"]="1"
    if source:env["NEXUS_VAULT_AGENT_FILE"]=str(Path(source).absolute())
    with open(".local/docker-key-session.log","a") as log:
        proc = subprocess.Popen([sys.executable,__file__,"watch",context,pod,token],
             start_new_session=True,stdin=subprocess.PIPE,stdout=log,stderr=log,env=env)
        with proc.stdin:
            proc.stdin.write(key)

if __name__ == "__main__":
    if sys.argv[1]=="watch":
        watch(*sys.argv[2:])
    elif sys.argv[1]=="start":
        start(sys.argv[2])
    elif sys.argv[1]=="stop":
        SESSION.unlink(missing_ok=True)
