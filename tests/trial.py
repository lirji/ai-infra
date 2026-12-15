"""临时试验的共同换模边界。遇到外部配置变更，版本冲突会终止恢复，避免覆盖他人配置。"""
from contextlib import contextmanager
from check import wait

@contextmanager
def active_policy(api):
    policy=api("/platform")["policy"]
    if not policy.get("ready") or not policy["shadow"] or policy["gap"]!=2:
        raise RuntimeError("需要可用的成对评测、仅观察状态和默认差值")
    api("/platform/policy",dict(policy,shadow=False))
    try:
        target=api()["policy"]["version"]
        wait(lambda:len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=target])==2)
        effective=api("/platform")["policy"]
        if effective["shadow"] or effective["approved_run"]!=policy["run"] or effective["version"]!=policy["version"]+1:
            raise RuntimeError("评测批次或策略发生变化")
        yield policy
    finally:
        api("/platform/policy",dict(policy,version=policy["version"]+1))
