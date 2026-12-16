"""备用环境升级后，逐台重启网关并持续检查唯一公开推理入口，不提交付费请求。"""
import collections
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path


def main():
    if subprocess.check_output(["docker","context","show"],text=True).strip()!="desktop-linux":
        raise RuntimeError("需要本机 Docker Desktop")
    ready=["bash","deploy/docker/roll-gateways","check"]
    for node in ("peer","gateway"):
        subprocess.run(ready,check=True)
        sql="""select (select count(*) from batch_cipher where waiting>0 or worker is not null)
            +(select count(*) from api_key where not revoked and expires>now())
            +(select count(*) from quality_job where state in ('queued','running'))"""
        if (Path(".local/budget/owner").read_text().strip()!="native" or
            subprocess.check_output(["docker","exec","nexus-openai-db-1","psql","-XAtqc",sql],text=True).strip()!="0"):
            raise RuntimeError("仅允许空闲备用工作区")
        n=0
        signal = subprocess.check_output(["docker","inspect","-f","{{.Config.StopSignal}}",f"nexus-openai-{node}-1"],text=True).strip()
        if signal != "SIGTERM":
            raise RuntimeError("先部署支持排空信号的网关")
        samples=collections.Counter()
        start=time.monotonic()
        task=subprocess.Popen(["docker","restart",f"nexus-openai-{node}-1"],stdout=subprocess.DEVNULL)
        try:
            while time.monotonic()-start<45:
                try:
                    with urllib.request.urlopen("http://127.0.0.1:19220/ready",timeout=2) as r:
                        n=int(r.read())
                    try:
                        with urllib.request.urlopen("http://127.0.0.1:19220/v1/models",timeout=2) as r:
                            raise RuntimeError("未认证请求意外成功")
                    except urllib.error.HTTPError as e:
                        if e.code!=401:raise
                    samples[n]+=1
                    if task.poll()==0 and n==2 and samples[1]>0:
                        break
                except (OSError,ValueError) as error:
                    print(type(error).__name__,getattr(error,"code",None),flush=True)
                    samples["errors"]+=1
                time.sleep(.05)
        finally:
            task.wait(timeout=50)
        print(node,dict(samples),round(time.monotonic()-start,2),flush=True)
        if task.returncode or samples["errors"] or not samples[1] or n!=2:
            raise RuntimeError("滚动重启未通过")
        for _ in range(20):
            if subprocess.run(ready).returncode==0: break
            time.sleep(.5)
        else:raise RuntimeError("工作节点心跳未恢复")


if __name__=="__main__":
    main()
