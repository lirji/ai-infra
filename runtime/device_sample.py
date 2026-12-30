"""采集本机 NVIDIA 功率与显存。每次采样保留查询耗时，采集失败即退出且不补零。"""
import argparse
import csv
from decimal import Decimal
import json
import subprocess
import time


def snapshot():
    start = time.monotonic_ns()
    text = subprocess.check_output([
        "nvidia-smi", "--query-gpu=uuid,name,driver_version,vbios_version,memory.total,memory.used,power.draw",
        "--format=csv,noheader,nounits"], text=True, timeout=5)
    end = time.monotonic_ns()
    devices = {}
    for uid, model, driver, firmware, capacity, used, watts in csv.reader(text.splitlines(),skipinitialspace=True):
        power = Decimal(watts)*1000
        if (not power.is_finite() or power<=0 or power!=int(power) or uid in devices
                or not all(k.strip() and k!="N/A" for k in (uid,model,driver,firmware))
                or not 0<=int(used)<=int(capacity) or int(capacity)<=0):
            raise ValueError("设备遥测无效")
        devices[uid] = dict(model=model,driver=driver,firmware=firmware,capacityMiB=int(capacity),
                            usedMiB=int(used),powerMw=int(power))
    if not devices:
        raise ValueError("设备缺失")
    return dict(atUs=(start+end)//2000, uncertaintyUs=(end-start+1999)//2000, devices=devices)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples",required=True,type=int)
    parser.add_argument("--period-ms",type=int,default=1000)
    args=parser.parse_args()
    if not 2<=args.samples<=100000 or not 100<=args.period_ms<=60000:
        parser.error("采样数或间隔无效")
    start=time.monotonic()
    for i in range(args.samples):
        time.sleep(max(0,start+i*args.period_ms/1000-time.monotonic()))
        print(json.dumps(snapshot(),allow_nan=False),flush=True)
