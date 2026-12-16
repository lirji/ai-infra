"""本机离线切换预算归属。两套账本未合并，操作者必须先完成对账。"""
import argparse
import fcntl
import os
import socket
import subprocess
from pathlib import Path

def idle(compose):
    sql="""select (select count(*) from api_key where not revoked and expires>now())
    +(select count(*) from quality_job where state in ('queued','running'))
    +(select count(*) from batch_cipher where waiting>0 or worker is not null)"""
    return subprocess.check_output(compose+["exec","-T","db","psql","-XAtq","-U","nexus",
        "-v","ON_ERROR_STOP=1","-c",sql],timeout=15,text=True).strip()=="0"

def change(target):
    owner=Path(".local/budget/owner")
    with owner.with_name("switch.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        old=owner.read_text().strip()
        if old not in ("native","docker"):raise SystemExit("预算归属异常")
        if old==target:return
        for name in ("gateway","peer","control","quality"):
            pid=Path(".local",name+".pid")
            if pid.exists():
                try:os.kill(int(pid.read_text()),0)
                except ProcessLookupError:continue
                raise SystemExit("请先停止原生控制面、评测与网关")
        for port in (19101,19102,19109):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",port))
        base=["docker","compose"]
        compose=base+["-f","deploy/docker/compose.yaml"]
        if subprocess.check_output(compose+["--profile","rolling","ps","-q","gateway","peer","spare","control","control-peer","quality"],timeout=15).strip():
            raise SystemExit("请先停止 Docker 控制面、评测与网关")
        if not idle(base) or not idle(compose):raise SystemExit("存在活动密钥、评测或批次")
        tmp=owner.with_name("owner.new")
        tmp.write_text(target+"\n")
        tmp.chmod(0o644)
        tmp.replace(owner)
        print(old,"→",target)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("target",choices=["native","docker"])
    parser.add_argument("--reconciled",action="store_true",required=True)
    change(parser.parse_args().target)
