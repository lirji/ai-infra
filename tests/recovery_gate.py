"""在空闲研发项目临时灰度期间触发可捕获异常，验证恢复与旧批次拒绝。"""
import uuid
from trial import active_policy
from check import wait
from live import api
from rollout import run

class StopTrial(Exception):
    pass

def evaluate(admin,mini,full):
    policy=admin("/platform")["policy"]
    assert policy["ready"] and policy["shadow"]
    admin("/platform/policy",dict(policy,shadow=False,run=str(uuid.uuid4())),409)
    with active_policy(admin):
        assert admin("/platform")["policy"]["approved_run"]==policy["run"]
        raise StopTrial()

def verify():
    before=api()["history"][0]
    previous=api("/platform")["policy"]
    try:
        run(True,quality=evaluate)
    except StopTrial:
        pass
    else:raise AssertionError("异常没有传播到调用方")
    current=api()
    assert current["history"][0]["id"]==before["id"] and not current["history"][0]["baseline"]
    wait(lambda:len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=current["policy"]["version"]])==2)
    final=api("/platform")
    assert not any(k["active"] for k in final["keys"])
    assert final["policy"]==dict(previous,version=previous["version"]+2)
    print("stale batch denied, policy restored, original model active, temporary keys revoked")

if __name__=="__main__":
    verify()
