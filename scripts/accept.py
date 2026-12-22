"""本机双端综合验收。仅短时管理心跳和独立管理员登录验证，绝不发起推理或切换流量。"""
import argparse
import json
import os
import re
import subprocess
import time
from urllib.parse import urlencode

import cutover
import doctor
from availability import read_local


def summary(native):
    """每个控制面独立检查，不能用另一实例的数据补齐积压和采样时刻。"""
    nodes={19101} if native else {19134,19135}
    query='{job="java",__name__=~"nexus_summary_pending_days|nexus_summary_oldest_seconds|nexus_maintenance_last_success_seconds"}[20s]'
    raw=read_local(19105 if native else 19205,"/api/v1/query?"+urlencode({"query":query}),limit=131072)
    samples={}
    now=time.time()
    for row in raw["data"]["result"]:
        labels=row["metric"]
        task=labels["task"]
        node=int(labels["instance"].rsplit(":",1)[1])
        key=(node,task,labels["__name__"])
        stamp,value=row["values"][-1]
        if key in samples or not 0<=now-stamp<=12:return False
        samples[key]=float(value)
    for node in nodes:
        for task in ("backlog","usage","ledger"):
            stamp=samples.get((node,task,"nexus_maintenance_last_success_seconds"),0)
            if not 0<=now-stamp<=60:return False
            if task!="backlog" and any(samples.get((node,task,field))!=0 for field in
                                      ("nexus_summary_pending_days","nexus_summary_oldest_seconds")):return False
    return raw["status"]=="success" and not raw.get("warnings")


def performance(report):
    return (report["ok"] and report["rounds"]>=10 and report["gaps"]==0
            and set(report["success_p95_ms"])=={"native_ready","native_pulse","docker_ready","docker_pulse"}
            and all(type(v) is int and 0<=v<=1000 for v in report["success_p95_ms"].values()))


class GateFailure(Exception):
    """只回显内部固定验收阶段，不透传上游正文。"""


def verify(expected):
    def command(*args):
        return subprocess.check_output(args,text=True,timeout=120,stderr=subprocess.DEVNULL).strip()
    head=command("git","rev-parse","HEAD")
    if expected and (not re.fullmatch("[a-f0-9]{7,40}",expected) or not head.startswith(expected)):
        raise GateFailure("提交不匹配")
    if command("git","status","--porcelain","--untracked-files=normal"):
        raise GateFailure("工作区存在未交付差异")
    print("本机提交",head,flush=True)
    if not json.loads(command("scripts/docker-openai","verify-release","--json"))["ok"]:
        raise GateFailure("部署制品校验失败")
    result=doctor.diagnose(True)
    print("深查",len(result["checks"]),"项",list(result["issues"]),"账务",result["billing_alerts"]["status"],flush=True)
    if result["billing_alerts"]["status"] not in {"ok","review"}:raise GateFailure("账务异常无法核对")
    if not result["ok"] or result["checks"]["billing"].get("owner")!="native" or result["large_log_bytes"]!={}:
        raise GateFailure("双端状态未通过")
    if not all(summary(side) for side in (True,False)):raise GateFailure("汇总积压或采样未就绪")
    sample=cutover.measure(10,lambda seconds:time.sleep(seconds))
    print(json.dumps(sample),flush=True)
    if not performance(sample):raise GateFailure("连续性或心跳延迟未通过")
    # 只允许脚本默认的登录、权限、退出和旧会话拒绝。不透传写入选项与管理密码。
    env={k:os.environ[k] for k in ("HOME","PATH","TMPDIR","LANG") if k in os.environ}
    command_result=subprocess.run(["node","tests/casdoor_admin.mjs"],env=env,timeout=180,
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if command_result.returncode:raise GateFailure("管理员权限或注销复验未通过")
    print("PASS 制品、策略、深度账本、汇总进度、双端心跳、管理员权限和旧会话拒绝")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit",help="期望的 Git 提交前缀，至少七位")
    args=parser.parse_args()
    try:verify(args.commit)
    except GateFailure as error:
        raise SystemExit(str(error)) from None
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:
        raise SystemExit("验收未通过，错误类型 "+type(error).__name__) from None
