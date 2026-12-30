"""在真实工单导入后，以原 HTTP 控制面检查同应用队列隔离。"""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from uuid import uuid4

import check
from task_purge import attempt


def verify(db,task,steps,cursor):
    task_id=task["taskId"]
    detail="/tasks/"+task_id+"?app=support"
    def snapshot(version,queue="sales",identity=task_id,org=3):
        tasks=json.dumps([dict(task=identity,queue="support")])
        agents=json.dumps([dict(actor="admin",revision=org,queue=queue)])
        return f"select publish_task_queues(1,'alpha','support',{version},'{uuid4()}','{tasks}','{agents}')"
    def submit(status):
        headers={"Idempotency-Key":str(uuid4()),"X-Nexus":"console",
                 "Authorization":"Basic "+base64.b64encode(("admin:"+os.environ["ADMIN_PASSWORD"]).encode()).decode()}
        return check.call(check.admin+"1/analysis-jobs",
                    dict(app="support",taskId=task_id,targetRevision=task["revision"],expectedRevision=0),headers,status)
    job=submit(202)["jobId"]
    initial=snapshot(1)
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(db.sql,[initial,initial]))==["1","1"]
    attempt(db,initial.replace("sales","other"),"QUEUE_CONFLICT")
    attempt(db,snapshot(3),"QUEUE_STALE")
    attempt(db,snapshot(2,identity=str(uuid4())),"QUEUE_TASK_SCOPE")
    attempt(db,snapshot(2,org=1),"QUEUE_MEMBER_SCOPE")
    # 后台可在断言前投递。用同一快照覆盖两种位置，保留重复项以识别重复投递。
    count="""select count(*) from (
        select project,topic from event_outbox union all select project,topic from event_history
    ) events where project=1 and topic='TASK_QUEUE_CHANGED'"""
    assert db.sql(count)=="1"
    db.sql("""with moved as (delete from event_outbox where project=1 and topic='TASK_QUEUE_CHANGED' returning *)
              insert into event_history(project,seq,topic,reference,created)
              select project,seq,topic,reference,created from moved""")
    assert db.sql(count)=="1"
    check.manage(steps+"&cursor="+cursor,user="admin",p=1,status=409)
    for path in (detail,steps,"/analysis-jobs/"+job+"?app=support"):
        check.manage(path,user="admin",p=1,status=404)
    assert check.manage("/tasks?app=support&taskRef=t42",user="admin",p=1)=={"items":[]}
    submit(404)
    assert db.sql(snapshot(2,"support"))=="2"
    check.manage("/analysis-jobs/"+job+"?app=support",user="admin",p=1,status=404)
    assert check.manage(detail,user="admin",p=1)["taskId"]==task_id
    submit(202)
    print("PASS queue scope, atomic replay, stale directory, cursor, job and task visibility")
