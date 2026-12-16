"""本机隔离 Vault。所有敏感参数经标准输入传入，绝不进入容器配置和命令行。"""
import json
import os
import subprocess
import time
from pathlib import Path

BASE=Path.home()/".local/share/nexusai-vault"
LOGIN=BASE/"runtime.json"
INIT=BASE/"bootstrap.json"
RECOVERY=BASE/"unseal"
MARKER=Path(".local/use-vault")
SERVER="nexus-vault-vault-1"
IMAGE="hashicorp/vault@sha256:dfa48c2fa2b0099ccb47681ec5c4804bf5aec9d6879ecfee07ad4b92a5427ad6"

def run(args,token="",payload=b"",allow_sealed=False):
    if isinstance(payload,dict):payload=json.dumps(payload).encode()
    if isinstance(payload,str):payload=payload.encode()
    cmd=["docker","--context","desktop-linux","exec","-i",SERVER,"sh","-ec",
        'IFS= read -r VAULT_TOKEN; export VAULT_TOKEN; exec vault "$@"',"sh",*args.split()]
    result=subprocess.run(cmd,input=token.encode()+b"\n"+payload,capture_output=True,timeout=10)
    if result.returncode and not (allow_sealed and result.returncode==2):
        raise RuntimeError("本机 Vault 操作未完成 "+args.split()[0])
    return result.stdout

def check_server():
    state=subprocess.check_output(["docker","--context","desktop-linux","inspect","--format",
        "{{.Config.Image}} {{.HostConfig.NetworkMode}}",SERVER],timeout=6).decode().strip()
    if state!=IMAGE+" none":raise RuntimeError("Vault 实例或网络配置不符")

def protect(path,value):
    with path.open("xb") as f:
        f.write(value)
        f.flush()
        os.fsync(f.fileno())

def read_key():
    # 每次发放一次短期令牌，只有单条密钥的读取权限。
    check_server()
    auth=json.loads(run("write -format=json auth/approle/login -",payload=LOGIN.read_bytes()))
    token=auth["auth"]["client_token"]
    data=json.loads(run("read -format=json nexus/data/openai",token))["data"]["data"]
    key=data["key"].encode()
    if not key or len(key)>4096 or any(b<33 or b>126 for b in key):
        raise ValueError("Vault 密钥格式无效")
    return key

def setup():
    os.umask(0o077)
    BASE.mkdir(mode=0o700,parents=True,exist_ok=True)
    BASE.chmod(0o700)
    check_server()
    for attempt in range(20):
        try:
            state=json.loads(run("status -format=json",allow_sealed=True))
            break
        except RuntimeError:
            if attempt==19:raise
            time.sleep(1)
    if not state["initialized"]:
        if any(p.exists() for p in (INIT,LOGIN,RECOVERY)):raise RuntimeError("本机已有恢复材料，拒绝覆盖")
        if not os.getenv("OPENAI_API_KEY"):raise RuntimeError("首次迁移缺少 OpenAI 凭据")
        protect(INIT,run("operator init -key-shares=1 -key-threshold=1 -format=json"))
    if INIT.exists():
        bootstrap=json.loads(INIT.read_bytes())
        if not RECOVERY.exists():protect(RECOVERY,bootstrap["unseal_keys_b64"][0].encode())
    if state["sealed"]:
        run("write -format=json sys/unseal key=-",payload=RECOVERY.read_bytes())
    if INIT.exists():
        root=bootstrap["root_token"]
        if "nexus/" not in json.loads(run("secrets list -format=json",root)):
            run("secrets enable -path=nexus kv-v2",root)
        if "approle/" not in json.loads(run("auth list -format=json",root)):
            run("auth enable approle",root)
        run("policy write nexus-reader -",root,'path "nexus/data/openai" { capabilities = ["read"] }')
        role="auth/approle/role/nexus-reader"
        run("write "+role+" token_policies=nexus-reader token_no_default_policy=true token_num_uses=1 token_ttl=60s token_max_ttl=60s",root)
        if not LOGIN.exists():
            credentials={"role_id":run("read -field=role_id "+role+"/role-id",root).decode().strip(),
                         "secret_id":run("write -field=secret_id -f "+role+"/secret-id",root).decode().strip()}
            protect(LOGIN,json.dumps(credentials).encode())
        key=os.environ["OPENAI_API_KEY"]
        # CAS=0 防止中断后重复覆盖；核对之前已经写入的版本。
        try:
            run("write nexus/data/openai -",root,{"data":{"key":key},"options":{"cas":0}})
        except RuntimeError:
            if read_key()!=key.encode():raise
        if read_key()!=key.encode():raise RuntimeError("密钥核对失败")
        run("token revoke -self",root)
        INIT.unlink()
    read_key()
    MARKER.touch()
    print("Vault 已解封，单次只读凭据验证成功")

if __name__=="__main__":setup()
