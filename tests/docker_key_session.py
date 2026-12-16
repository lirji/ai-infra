"""在一次性无网络容器中验证内存卷补写和已有值保护，不读取真实凭据。"""
import os,subprocess,sys,tempfile,time
from pathlib import Path

script=Path("deploy/docker/key_session.py").resolve()
env={k:os.environ[k] for k in ("HOME","PATH","DOCKER_CONFIG","TMPDIR") if k in os.environ}
with tempfile.TemporaryDirectory() as d:
    Path(d,".local").mkdir()
    os.chdir(d)
    def docker(*args):
        return subprocess.check_output(["docker",*args],env=env,timeout=30)
    pod=docker("run","--rm","-d","--network=none","--tmpfs","/keys","nginx:1.27-alpine","sleep","210").decode().strip()
    try:
        subprocess.run([sys.executable,script,"start",pod],env={**env,"OPENAI_API_KEY":"session-probe"},check=True)
        assert docker("exec",pod,"cat","/keys/openai")==b"session-probe"
        docker("exec",pod,"rm","/keys/openai")
        time.sleep(27)
        assert docker("exec",pod,"cat","/keys/openai")==b"session-probe"
        docker("exec",pod,"sh","-c","printf rotated >/keys/openai")
        time.sleep(23)
        assert docker("exec",pod,"cat","/keys/openai")==b"rotated"
        print("恢复空卷、保护新值通过",flush=True)
        source=Path(d)/"agent"
        source.write_text("initial")
        source.chmod(0o600)
        subprocess.run([sys.executable,script,"start",pod],env={**env,"NEXUS_VAULT_AGENT_FILE":str(source)},check=True)
        assert docker("exec",pod,"cat","/keys/openai")==b"initial"
        source.write_text("next")
        time.sleep(24)
        assert docker("exec",pod,"cat","/keys/openai")==b"next"
        source.chmod(0o644)
        time.sleep(24)
        docker("exec",pod,"test","!","-e","/keys/openai")
        print("文件轮换与权限失效保护通过")
    finally:
        subprocess.run([sys.executable,script,"stop"],env=env,check=True)
        docker("stop","-t","1",pod)
