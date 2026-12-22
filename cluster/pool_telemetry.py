"""从本机或受信任的主机快照复核专用模型池。只生成建议，不调用推理或写集群。"""
import argparse
import csv
import json
import socket
import re
import subprocess
import sys
import time
from business_pool import prepare


def sample(pool):
    """每个专属空闲节点在部署前执行。记录原始卡号，不能将其他池的空闲卡合并。"""
    raw = subprocess.check_output(["nvidia-smi","--query-gpu=uuid,name,memory.free",
                                   "--format=csv,noheader,nounits"],timeout=8,text=True)
    cards = [dict(id=uid,sku=sku.replace(" ","-"),free=int(free)) for uid,sku,free in csv.reader(raw.splitlines(),skipinitialspace=True)]
    if not cards:
        raise ValueError("无 GPU 读数")
    return dict(node=socket.gethostname(), pool=pool, at=int(time.time()), cards=cards)


def advise(config, hosts, workers, sku, timeout_ms, now):
    """容量按同规格节点核算。只有同池、同制品、已就绪的本地副本可接收新请求。"""
    deploy = config["deployment"]
    pool = deploy["pool"]
    if not re.fullmatch("[A-Za-z0-9][a-zA-Z0-9_.-]{0,61}[a-zA-Z0-9]",sku) or type(timeout_ms) is not int or timeout_ms<1:
        raise ValueError("设备或队列时限无效")
    nodes, cards = {}, set()
    def fresh(row):
        return type(row["at"]) is int and 0 <= now-row["at"] <= 30
    for host in hosts:
        node = host["node"]
        if host["pool"]!=pool or not fresh(host):
            continue
        if not node or node in nodes or not host["cards"]:
            raise ValueError("主机重复或缺少读数")
        nodes[node]=[]
        for card in host["cards"]:
            if card["sku"]!=sku or not card["id"] or card["id"] in cards:
                raise ValueError("设备规格不符或重复占用")
            cards.add(card["id"])
            nodes[node].append(card["free"])
    current=config["current"]
    ids=set()
    candidates=[]
    active=0
    expired=False
    ready=0
    for worker in workers:
        if worker["pool"]!=pool or worker["model"]!=config["model"] or worker["digest"]!=deploy["model_digest"]:
            continue
        name=worker["id"]
        if not name or name in ids:
            raise ValueError("副本标识无效")
        ids.add(name)
        if not fresh(worker) or worker["ready"] is not True:
            continue
        ready+=1
        load,queued,wait=(worker[k] for k in ("active","queued","oldest_ms"))
        if any(type(v) is not int or v<0 for v in (load,queued,wait)):
            raise ValueError("负载读数无效")
        active+=load+queued
        if queued and wait>=timeout_ms:
            expired=True
            continue
        if load+queued<config["memory"]["concurrency"]:
            candidates.append((load+queued,name))
    # 指标缺失时冻结缩容，仍允许根据可见的排队压力扩容。
    complete=len(ids)==current==ready
    if not complete:
        active=max(active,current*config["scaling"]["target"])
    result=prepare(**dict(config,nodes=nodes,active=active))
    spec=result["manifest"]["items"][0]["spec"]["template"]["spec"]
    spec["nodeSelector"]["nvidia.com/gpu.product"]=sku
    spec["affinity"]={"nodeAffinity":{"requiredDuringSchedulingIgnoredDuringExecution":{
        "nodeSelectorTerms":[{"matchFields":[{"key":"metadata.name","operator":"In","values":sorted(nodes)}]}]}}}
    result.update(decision="HOLD" if expired or not candidates or not complete else "REVIEW",
                  staleOrMissing=not complete, queueExpired=expired,
                  eligible=[name for _,name in sorted(candidates)])
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample",metavar="POOL",help="在当前节点读取 NVIDIA 显存")
    args=parser.parse_args()
    try:
        data=sample(args.sample) if args.sample else advise(**json.load(sys.stdin),now=int(time.time()))
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
        data=dict(decision="HOLD",reason="设备、容量或监控证据不完整")
    print(json.dumps(data,ensure_ascii=False))
    if data.get("decision")=="HOLD":
        raise SystemExit(2)
