"""隔离验证付费开关、原授权与单次放行。没有模型调用或外部副作用。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from private_database import temporary_database
from rollup import Database
from task_purge import attempt


def verify(private):
    db=Database(private)
    sql=db.sql
    sql("""create table project(id integer primary key,tenant text); insert into project values(1,'alpha');
        create table event_outbox(project int,topic text,reference text);""")
    for v in (58,59,60,61,63,66,67,68,69,70,72,73,74,77,84,85,86,87,88):
        migration,=Path("control/src/main/resources/db/migration").glob(f"V{v}__*.sql")
        sql(migration.read_text())
    task,trial=uuid4(),uuid4()
    sql(f"""insert into task_identity values('{task}',1,'alpha','app','t','v1',100);
        insert into execution_budget(project,tenant_ref,kind,ref,cap,expires_at) values
        (1,'alpha','PROJECT','00000000-0000-0000-0000-000000000000',1000,now()+interval '1 hour'),
        (1,'alpha','TASK','{task}',1000,now()+interval '1 hour'),
        (1,'alpha','TRIAL','{trial}',1000,now()+interval '1 hour');
        insert into feature_grant values(1,'alpha','agent','app','SKILL_RUN',now()+interval '1 hour',1);
        create role worker login password '{private[1]}';
        grant execute on function admit_execution(uuid,bigint,text,bigint) to worker;""")
    worker=Database(private)
    worker.cmd[worker.cmd.index("nexus")]="worker"

    def reserve(op):
        return f"select reserve_execution(1,'alpha','{task}','{trial}','{op}',1,repeat('a',64),10)"

    def prepare(generation=3,reason=None,cost=3):
        op,ticket=uuid4(),uuid4()
        assert sql(reserve(op))=="RESERVED"
        column=",writer_generation" if generation is not None else ""
        value=f",{generation}" if generation is not None else ""
        attempt(db,f"""insert into execution_permit(ticket,project,tenant_ref,intent,attempt,app,subject_ref,
            action,grant_revision,grant_created,worker,epoch,lease_until{column})
            select '{ticket}',project,tenant_ref,'{op}',1,app,subject_ref,action,revision,created_at,
            'worker',7,now()+interval '1 minute'{value} from task_live_grant""",reason)
        return (f"select admit_execution('{ticket}',7,repeat('a',64),10)",
                f"select cancel_execution('{ticket}')",
                f"select settle_execution(1,'alpha','{op}',1,gen_random_uuid(),{cost})")

    def switch(revision,enabled):
        return f"select change_execution_switch('PAID',{revision},{enabled},gen_random_uuid())"

    attempt(db,reserve(uuid4()),"EXECUTION_STOPPED")
    assert sql("select sum(pending) from execution_budget")=="0"
    assert sql(switch(1,True))=="2"
    attempt(db,switch(1,True),"SWITCH_CONFLICT")
    # 迁移前已签出但尚未执行的旧票不得在新环境首次放行，原费用键继续可结算。
    legacy,_,reconcile=prepare(None,cost=0)
    migration,=Path("control/src/main/resources/db/migration").glob("V95__*.sql")
    sql(migration.read_text())
    attempt(worker,legacy,"WRITER_STALE")
    assert sql(reconcile)=="SETTLED"
    assert attempt(worker,legacy)=="CHECK_REQUIRED"
    _,_,missing=prepare(None,"WRITER_STALE",0)
    assert sql(missing)=="SETTLED"
    lane="""insert into execution_writer(project,tenant_ref,app,action,worker,generation,valid_until)
        values(1,'alpha','app','SKILL_RUN','worker',1,now()+interval '1 hour')"""
    attempt(worker,lane,"permission denied")
    sql(lane)
    _,_,future=prepare(3,"WRITER_STALE",0)
    assert sql(future)=="SETTLED"
    old,_,release=prepare(1,cost=0)
    # 同名重建登录不能继承旧实例的执行权，必须由授权方另行推进代际。
    sql(f"""revoke execute on function admit_execution(uuid,bigint,text,bigint) from worker;
            drop role worker;
            create role worker login password '{private[1]}';
            grant execute on function admit_execution(uuid,bigint,text,bigint) to worker""")
    attempt(worker,old,"WRITER_STALE")
    sql("update execution_writer set generation=2,valid_until=now()")
    attempt(worker,old,"WRITER_STALE")
    attempt(db,"update execution_writer set generation=1","WRITER_GENERATION")
    attempt(db,"delete from execution_writer","WRITER_HISTORY")
    sql("update execution_writer set generation=3,valid_until=now()+interval '1 hour'")
    attempt(worker,old,"WRITER_STALE")
    assert sql(release)=="SETTLED"
    admit,cancel,settle=prepare()
    attempt(db,admit,"ADMISSION_DENIED")
    attempt(worker,admit.replace(",7,",",6,"),"ADMISSION_CONFLICT")
    attempt(worker,admit.replace(",10)",",11)"),"ADMISSION_CONFLICT")
    attempt(worker,admit.replace("'a'","'b'"),"ADMISSION_CONFLICT")
    attempt(worker,cancel,"permission denied")
    sql("update execution_budget set stopped=true where kind='TASK'")
    attempt(worker,admit,"ADMISSION_DENIED")
    sql("update execution_budget set stopped=false")
    # 待发事件与放行同事务，事件写失败后不留下已放行状态。
    sql("alter table event_outbox add constraint fail_notice check(topic<>'EXECUTION_ADMITTED')")
    attempt(worker,admit,"fail_notice")
    sql("alter table event_outbox drop constraint fail_notice")
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _:attempt(worker,admit),range(2)))==["ADMITTED","CHECK_REQUIRED"]
    assert sql(cancel)==sql(cancel)=="CHECK_REQUIRED"
    assert attempt(worker,admit)=="CHECK_REQUIRED"
    assert sql("select count(*) from event_outbox where topic='EXECUTION_ADMITTED'")=="1"
    assert sql("select count(*) from event_outbox where topic='EXECUTION_CANCELED'")=="1"
    assert sql("select sum(pending) from execution_budget")=="30"
    assert sql(settle)=="SETTLED"
    admit,cancel,_=prepare()
    assert sql(cancel)=="CANCELED"
    attempt(worker,admit,"ADMISSION_DENIED")
    admit,_,_=prepare()
    sql("update execution_permit set lease_until=now() where canceled_at is null")
    attempt(worker,admit,"ADMISSION_DENIED")
    admit,_,_=prepare()
    sql("update feature_grant set revision=revision+1")
    attempt(worker,admit,"ADMISSION_DENIED")
    admit,_,_=prepare()
    assert sql(switch(2,False))=="3"
    attempt(worker,admit,"ADMISSION_DENIED")
    assert sql(switch(3,True))=="4"
    attempt(worker,admit,"ADMISSION_DENIED")
    # 组织修订一旦接入，原登录名和功能修订相同也必须重新授权，旧票不能复活。
    admit,_,_=prepare()
    def directory(revision,active=True,dept="support",person="u1",hours=1):
        return (f"select sync_task_membership(1,'alpha','agent',{revision},'{person}','member','{dept}',"
                f"{active},'{sql('select now()')}'::timestamptz+interval '{hours} hours','{uuid4()}')")

    initial=directory(1)
    attempt(db,initial.replace("'alpha'","'other'"),"MEMBERSHIP_SCOPE")
    assert sql(initial)=="1"
    attempt(worker,admit,"ADMISSION_DENIED")
    sql("update feature_grant set org_revision=1")
    attempt(worker,admit,"ADMISSION_DENIED")
    assert sql("select count(*) from task_live_grant")=="1"
    leave=directory(3,False)
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(sql,[leave,leave]))==["3","3"]
    assert sql(initial)=="3"
    assert sql("select count(*) from task_live_grant")=="0"
    attempt(db,directory(2),"MEMBERSHIP_STALE")
    attempt(db,leave.replace("'support'","'other'"),"MEMBERSHIP_CONFLICT")
    assert sql(directory(4,hours=-1))=="4"
    sql("update feature_grant set org_revision=4")
    assert sql("select count(*) from task_live_grant")=="0"
    assert sql(directory(5,dept="ops",person="u2"))=="5"
    assert sql("select count(*) from task_live_grant")=="0"
    sql("update feature_grant set org_revision=5")
    assert sql("select count(*) from task_live_grant")=="1"
    assert sql("select count(*) from event_outbox where topic='TASK_MEMBERSHIP_CHANGED'")=="4"
    attempt(worker,admit,"ADMISSION_DENIED")
    # 用 V77 的末次完整快照作为起点，乱序重放不能提前恢复授予。
    def delta(revision,active=True):
        return directory(revision,active).replace("sync_task_membership","receive_task_membership")
    missing=delta(8)
    attempt(worker,missing,"permission denied")
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(sql,[missing,missing]))==["5","5"]
    attempt(db,missing.replace("'support'","'other'"),"MEMBERSHIP_CONFLICT")
    attempt(db,"update feature_grant set org_revision=8","MEMBERSHIP_NOT_CURRENT")
    assert sql("select count(*) from impact_voter")=="0"
    assert sql(delta(7))=="5"
    assert sql(directory(9))=="9"
    assert sql("select count(*) from task_live_grant")=="0"
    assert sql(delta(6,False))=="9"
    assert sql(missing)=="9"
    assert sql("select count(*) from task_live_grant")=="0"
    assert sql("select count(*) from event_outbox where topic='TASK_DIRECTORY_GAP'")=="1"
    assert sql("select count(*) from event_outbox where topic='TASK_DIRECTORY_READY'")=="1"
    sql("update feature_grant set org_revision=9")
    attempt(worker,admit,"ADMISSION_DENIED")
    # 即使授权方错误签发了一张其他队列的票，生效事务也必须拒绝，不释放未知费用。
    def queues(revision,queue):
        return f"""select publish_task_queues(1,'alpha','app',{revision},gen_random_uuid(),
              jsonb_build_array(jsonb_build_object('task','{task}','queue','desk')),
              jsonb_build_array(jsonb_build_object('actor','agent','revision',9,'queue','{queue}')))"""
    attempt(worker,queues(1,"other"),"permission denied")
    assert sql(queues(1,"other"))=="1"
    outside,_,_=prepare()
    before=sql("select sum(pending) from execution_budget")
    attempt(worker,outside,"ADMISSION_DENIED")
    assert sql("select sum(pending) from execution_budget")==before
    assert sql(queues(2,"desk"))=="2"
    attempt(worker,outside,"ADMISSION_DENIED")
    fresh,_,close=prepare()
    assert attempt(worker,fresh)=="ADMITTED"
    assert sql(close)=="SETTLED"
    admit,_,settle=prepare()
    import context_charge
    context_charge.verify(db,worker,task,trial)
    sql("select block_task(1,'alpha','app','t',gen_random_uuid(),1)")
    attempt(worker,admit,"ADMISSION_DENIED")
    sql("delete from feature_grant")
    sql(switch(4,False))
    assert sql(settle)=="SETTLED"
    assert sql("select sum(pending),sum(spent) from execution_budget")=="180|51"
    print("PASS stop generations, single admission, cancellation, expiry, membership changes, revocation, rollback and settlement")


if __name__=="__main__":
    with temporary_database() as instance:
        verify(instance)
