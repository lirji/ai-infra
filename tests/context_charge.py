"""摘要按原键核销，新消息和撤权使结果不可用。"""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from task_purge import attempt


def verify(db,worker,task,trial):
    sql=db.sql
    parent=uuid4()
    sql("""insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision,org_revision)
           values(1,'alpha','agent','app','TASK_READ',now()+interval '1 hour',1,9)""")
    def advance(v):
        return f"select advance_context(1,'alpha','{parent}','{task}','agent',{v},repeat('b',64))"
    def reserve(v,child,kind="SUMMARY"):
        return f"""select reserve_context(1,'alpha','{parent}',{v},repeat('b',64),'{kind}',
                          '{trial}','{child}',repeat('c',64),10)"""
    tickets={}
    sql("grant execute on function publish_context_result(uuid,bigint,uuid,text) to worker")
    def permit(child):
        ticket=tickets[child]=uuid4()
        sql(f"""insert into execution_permit(ticket,project,tenant_ref,intent,attempt,app,subject_ref,
            action,grant_revision,grant_created,worker,epoch,lease_until,writer_generation)
            select '{ticket}',project,tenant_ref,'{child}',1,app,subject_ref,action,revision,created_at,
            'worker',7,now()+interval '1 minute',3 from task_live_grant where action='SKILL_RUN'""")
        return f"select admit_execution('{ticket}',7,repeat('c',64),10)"
    def close(child,cost):
        receipt=uuid4()
        q=f"select settle_execution(1,'alpha','{child}',1,'{receipt}',{cost})"
        assert sql(q)==sql(q)=="SETTLED"
        return f"select publish_context_result('{tickets[child]}',7,'{receipt}',repeat('f',64))"
    visible="select count(*) from usable_context_result"
    assert sql(advance(1))=="1"
    child=uuid4()
    attempt(worker,reserve(1,child),"permission denied")
    attempt(db,reserve(1,child).replace("'b'","'a'"),"CONTEXT_CONFLICT")
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(sql,[reserve(1,child)]*2))==["CHECK_REQUIRED","RESERVED"]
    assert attempt(worker,permit(child))=="ADMITTED"
    assert sql(advance(2))=="2"
    attempt(db,reserve(2,uuid4()),"CONTEXT_PENDING")
    assert attempt(worker,close(child,6))=="STALE"
    assert sql(visible)=="0"
    child=uuid4()
    assert sql(reserve(2,child))=="RESERVED"
    old=permit(child)
    sql(advance(3))
    attempt(worker,old,"CONTEXT_STALE")
    close(child,0)
    child=uuid4()
    assert sql(reserve(3,child,"RECALL"))=="RESERVED"
    assert attempt(worker,permit(child))=="ADMITTED"
    publish=close(child,2)
    assert sql(visible)=="0"
    assert attempt(worker,publish.replace(",7,",",8,"))=="STALE"
    assert attempt(worker,publish)==attempt(worker,publish)=="READY"
    attempt(worker,publish.replace("'f'","'a'"),"CONTEXT_CONFLICT")
    assert sql("select count(*) from event_outbox where topic='CONTEXT_READY'")=="1"
    assert sql(visible)=="1"
    child=uuid4()
    assert sql(reserve(3,child))=="RESERVED"
    assert attempt(worker,permit(child))=="ADMITTED"
    sql("update execution_writer set generation=4")
    attempt(worker,close(child,0),"WRITER_STALE")
    assert sql(visible)=="1"
    sql("delete from feature_grant where action='TASK_READ'")
    assert sql(visible)=="0"
    print("PASS context reserve, stale before and after admission, receipt replay, recall and revocation")
