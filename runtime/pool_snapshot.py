"""由本机受信采集账户单次发布推理池快照。输出由同机网关读取，不触发扩缩。"""
import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time

from device_sample import snapshot


def collect(policy):
    if type(policy) is not dict or set(policy)!={"epoch","devices","state","ttlSec","floorMiB","tenantLimit"}:
        raise ValueError("配置不完整")
    for key in ("epoch","ttlSec","floorMiB","tenantLimit"):
        if type(policy[key]) is not int or not 1<=policy[key]<2**63:
            raise ValueError(key)
    expected=policy["devices"]
    if (not isinstance(expected,list) or not expected or not all(isinstance(v,str) and v.strip() for v in expected)
            or len(set(expected))!=len(expected) or policy["state"] not in ("ACTIVE","DRAIN")
            or policy["tenantLimit"]>=8):
        raise ValueError("设备或容量配置无效")
    start=int(time.time())
    devices=snapshot()["devices"]
    free=min(d["capacityMiB"]-d["usedMiB"] for d in devices.values())
    return dict(Epoch=policy["epoch"],SampledAt=start,Expires=start+policy["ttlSec"],
                State=policy["state"] if set(expected)==devices.keys() else "MISMATCH",
                Devices=len(devices),Expected=len(expected),FreeMiB=free,
                FloorMiB=policy["floorMiB"],TenantLimit=policy["tenantLimit"])


def publish(config,destination):
    if config.resolve()==destination.resolve():
        raise ValueError("输入输出不能相同")
    # 采集异常先发布不可用标记；文件系统本身故障由网关到期检查兜底。
    result={"State":"UNKNOWN"}
    try:
        result=collect(json.loads(config.read_text(encoding="utf8")))
    finally:
        with NamedTemporaryFile(dir=destination.parent,mode="w",delete=False) as f:
            json.dump(result,f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name,destination)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    publish(args.policy,args.output)
