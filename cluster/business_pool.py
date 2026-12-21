"""根据单池实测并发和显存生成计划。只输出 JSON，不对集群执行写操作。"""
import json
import sys

from controller import desired
from gpu_plan import plan
from kv_capacity import capacity


def prepare(workload, model, nodes, memory, deployment, scaling, active, current, elapsed):
    # 预检覆盖最大副本加滚动更新，不能仅在低谷负载下满足配额。
    if workload not in ("interactive", "rag", "agent", "evaluation", "indexing"):
        raise ValueError("业务类型无效")
    if type(elapsed) is not int or elapsed < 0 or type(deployment["quota"]) is not int:
        raise ValueError("配额或采样时间无效")
    target = desired(scaling, active, current, 0, elapsed)
    if scaling["target"] > memory["concurrency"]:
        raise ValueError("扩容阈值超过单副本 KV 容量")
    maximum = scaling["max"]
    reservation = capacity(nodes, **memory, tp=deployment["tp"], pp=deployment["pp"], replicas=maximum)
    manifest = plan(**deployment, replicas=maximum, served_model=model)
    manifest["items"][0]["spec"]["replicas"] = target
    return dict(workload=workload, queue="batch" if workload in ("evaluation", "indexing") else "interactive",
                desired=target, capacity=reservation, manifest=manifest)


if __name__ == "__main__":
    print(json.dumps(prepare(**json.load(sys.stdin)), indent=2))
