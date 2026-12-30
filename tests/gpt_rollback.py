"""独立临时项目验证真实控制面自动回退。仅注入合成终态事件，不允许模型出站。"""
import os
from uuid import uuid4
import budget
import check
from private_database import temporary_database
from rollout import bucket


def drill(base):
    check.admin=base+"/admin/v1/projects/"
    stable=check.manage()["history"][0]
    assert stable["provider"]=="mock"
    target=check.manage("/models",dict(provider="mock",model="mock-canary"))
    keys=[]
    for _ in range(6):
        keys.append(check.manage("/keys",dict(label="灰度故障演练",hours=1)))
        if bucket(2,keys[0])!=bucket(2,keys[-1]):
            break
    low,high=sorted((keys[0],keys[-1]),key=lambda k:bucket(2,k))
    percent=bucket(2,high)
    assert bucket(2,low)<percent
    rev=check.manage("/revisions",dict(check.publish(target["id"],stable["revision"]),percent=percent))["revision"]
    def receipt(key,revision,state):
        event=dict(id=str(uuid4()),key=key["id"],project=2,revision=revision,outcome=state,
                   duration=20,input=2,output=3,cached=0)
        check.call(base+"/internal/v1/usage",event,budget.HEADERS)
        return event
    receipt(high,stable["revision"],"SUCCEEDED")
    for state in ("SUCCEEDED","FAILED","SUCCEEDED","FAILED"):
        receipt(low,rev,state)
    current=check.manage()["history"][0]
    assert current["revision"]==rev and current["window"]==dict(samples=4,failures=2)
    last=receipt(low,rev,"FAILED")
    after=check.manage()["history"][0]
    assert after["automatic"] and after["revision"]==rev+1 and after["id"]==stable["id"]
    check.call(base+"/internal/v1/usage",last,budget.HEADERS)
    assert check.manage()["history"][0]["revision"]==rev+1
    print("PASS synthetic usage, two successes, three failures, automatic rollback and replay",rev,rev+1)


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("需要启用断言")
    for k in ("DB_PASSWORD","ADMIN_PASSWORD","TEAM_PASSWORD"):
        os.environ[k]=uuid4().hex
    with temporary_database() as private:
        budget.run(drill,private=private,extra={"NEXUS_PROVIDER":"mock","JAVA_TOOL_OPTIONS":"-XX:TieredStopAtLevel=1"})
