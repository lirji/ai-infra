"""执行一个已登记的本地只读技能作业。作业号不能指定文件名、代码、身份或费用。"""
import argparse
import json
import os
from pathlib import Path
import stat
import shutil
import subprocess
from uuid import UUID,uuid4

from skills.__main__ import dump
from skills.bound import invoke,fingerprint


def query(statement):
    """固定回环数据库。标准输入只传程序构造的语句，密码不放入命令行或隔离子进程。"""
    env=dict(PGPASSWORD=os.environ["TASK_DB_PASSWORD"],PGCONNECT_TIMEOUT="3",
             PGOPTIONS="-c statement_timeout=3000 -c lock_timeout=1500")
    port=int(os.environ["TASK_DB_PORT"])
    if not 0<port<=65535:
        raise ValueError()
    db=os.environ["TASK_DB_NAME"]
    if not db.isidentifier():
        raise ValueError()
    result=subprocess.run([shutil.which("psql") or "psql","-XqAt","-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p",str(port),
        "-U",os.environ["TASK_DB_USER"],"-d",db],input=statement,text=True,env=env,capture_output=True,timeout=7,check=True)
    return result.stdout.strip()


def run(job,root,sql=query):
    """旧票只能等超时回收，无法重新提交结果。至多运行三次，不重用旧绑定。"""
    key=f"'{UUID(str(job))}','{uuid4()}'"
    def current(acquire=False):
        raw=sql(f"select skill_ticket({key},{'true' if acquire else 'false'})")
        if not raw:
            raise PermissionError()
        return json.loads(raw)
    original=current(True)
    task={k:original[k] for k in ("project","app","subject","taskRef","purpose","scope","code","inputDigest")}
    def load(limit):
        path=root/str(UUID(original["inputRef"]))
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError()
            return source.read(limit)
    try:
        result=invoke(task,load,current)
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError):
        result=dict(status="failed")
    status=result["status"].upper()
    count=int(result.get("findingCount",0))
    cut="true" if result.get("truncated") is True else "false"
    if status not in ("PASS","REVIEW","INVALID","FAILED"):
        raise ValueError()
    pin=fingerprint(dump(result).encode())
    if sql(f"select finish_skill({key},'{status}',{count},{cut},'{pin}')")!="t":
        raise PermissionError()
    return status


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job",type=UUID)
    args=parser.parse_args()
    try:
        result=run(args.job,Path(os.environ["SKILL_EXPORT_ROOT"]))
    except (ValueError,KeyError,OSError,RuntimeError,subprocess.SubprocessError):
        print("UNAVAILABLE")
        raise SystemExit(2)
    print(result)
    raise SystemExit(0 if result=="PASS" else 1 if result=="REVIEW" else 2)
