"""两个临时实例之间只搬运本次合成的业务快照，控制清单单独取自删除后的来源。"""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from private_database import temporary_database
from rollup import Database
from task_purge import attempt


def setup(private):
    db=Database(private)
    db.sql("create table project(id int primary key,tenant text); insert into project values(1,'alpha')")
    for version in (58,59,60,61,66,68,69,70,72,75,76,78,80,81,82,90):
        file,=Path("control/src/main/resources/db/migration").glob(f"V{version}__*.sql")
        db.sql(file.read_text())
    return db


def transfer(db,tool,*args):
    binary=Path(db.cmd[0]).with_name(tool)
    subprocess.run([str(binary),*db.cmd[db.cmd.index("-h"):-1],"-d","postgres","--data-only",
                    "--no-owner","--no-privileges",*args],env=db.env,timeout=30,check=True)


def verify(source,target,private,archive):
    source.sql("""insert into task_identity(project,tenant_ref,app,task_ref,mapping_revision,opened_at)
        values(1,'alpha','desk','deleted','v1',1),(1,'alpha','desk','kept','v1',2);
        insert into task_value_snapshot values(1,'alpha','desk',0,3,3,1,repeat('a',64),repeat('b',64),'{"decision":"HOLD"}');
        insert into task_timeline(project,task_id,version,cutoff,business_state,complete,steps)
          select project,id,repeat('a',64),3,'OPEN',false,'[]' from task_identity;
        insert into task_request_link select gen_random_uuid(),project,id,1 from task_identity;
        insert into task_delivery_link select project,task_id,'ops',task_id::text,request_id,repeat('c',64) from task_request_link;
        insert into task_projection_seal select project,version,task_id,revision,repeat('d',64) from task_timeline;
        insert into step_event select project,id,'app',id::text,id::text,1,repeat('e',64) from task_identity;
        insert into task_cost_pool(project,tenant_ref,app,pool_ref,revision,category,period_start,period_end,
            fingerprint,net,excluded,unallocated) values(1,'alpha','desk','pool',1,'INFRA',0,3,repeat('c',64),10,0,0);
        insert into task_cost_pool(project,tenant_ref,app,pool_ref,revision,category,period_start,period_end,
            fingerprint,net,excluded,unallocated,previous_digest)
            values(1,'alpha','desk','pool',2,'INFRA',0,3,repeat('d',64),12,0,0,repeat('c',64));
        insert into task_cost_share select 1,'alpha','desk','pool',1,id,5 from task_identity;
        insert into task_window_pool values(1,'alpha','desk',repeat('a',64),'pool',1);
        insert into feature_grant values(1,'alpha','old','desk','TASK_READ',now()+interval '1 year',8);""")
    stream=uuid4()
    source.sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,
        active,page_required,stage_events,pack_required,delta_required,daily_delta)
        values('{stream}',1,'alpha','desk','source','v1',true,true,true,true,true,true);
        insert into task_ingest_page(stream_id,sequence_no,input_digest,page_no,page_ref,page_digest,
            through_offset,row_count,byte_count)
          select '{stream}',1,repeat('a',64),i,i::text,repeat('b',64),i,1,1 from generate_series(1,2) i;
        insert into task_projection_delta(stream_id,sequence_no,page_no,digest,received_day)
          select '{stream}',1,i,encode(sha256(convert_to(i::text,'UTF8')),'hex'),date '2025-12-30'+i
          from generate_series(1,2) i""")
    for db in (source,target):
        db.sql("""create table december partition of task_delta_detail for values from ('2025-12-31') to ('2026-01-01');
                  create table january partition of task_delta_detail for values from ('2026-01-01') to ('2026-01-02')""")
    source.sql("insert into task_delta_detail select received_day,stream_id,sequence_no,page_no,digest,page_no::text from task_projection_delta")
    transfer(source,"pg_dump","-Fc","-f",str(archive)+".dec","-t","december")
    delta=source.sql("select recovery_delta_digest(1,'alpha','desk')")
    transfer(source,"pg_dump","-Fc","-f",str(archive)+".jan","-t","january")
    image=source.sql("select task_image_digest(1,'alpha','desk')")
    transfer(source,"pg_dump","-Fc","-f",archive,"-t","task_identity","-t","task_value_snapshot",
             "-t","task_source_checkpoint","-t","task_ingest_page","-t","task_projection_delta",
             "-t","task_cost_pool","-t","task_cost_share","-t","task_window_pool",
             "-t","task_request_link","-t","task_delivery_link","-t","step_event","-t","task_projection_seal",
             "-t","task_timeline","-t","task_timeline_revision_seq","-t","feature_grant")
    source.sql(f"select block_task(1,'alpha','desk','deleted','{uuid4()}',9)")
    manifest=source.sql("""select jsonb_build_object('project',1,'tenant','alpha','app','desk','revision',9,
        'blocks',jsonb_agg(jsonb_build_object('task',task_ref,'request',request_id,'revision',source_revision)
        order by task_ref)) from task_block where project=1 and tenant_ref='alpha' and app='desk'""")
    digest=source.sql(f"select encode(sha256(convert_to('{manifest}'::jsonb::text,'UTF8')),'hex')")
    batch=str(uuid4())
    sql=target.sql
    register=f"""insert into task_recovery(recovery_id,project,tenant_ref,app,image_revision,control_revision,
       image_digest,manifest_digest,valid_until) values('{batch}',1,'alpha','desk',8,9,'{image}','{digest}',now()+interval '1 hour')"""
    attempt(target,register.replace(",8,9,",",8,7,"),"check constraint")
    sql(register)
    transfer(target,"pg_restore","--single-transaction","--exit-on-error",archive)
    transfer(target,"pg_restore","--single-transaction","--exit-on-error",str(archive)+".dec")
    assert sql("select previous_revision from task_cost_pool where revision=2")=="1"
    assert sql("select count(*) from task_timeline")=="2"
    assert sql("select nextval('task_timeline_revision_seq')")=="3"
    assert sql("select subject_ref from feature_grant")=="old"
    assert sql("select count(*) from task_live_grant")=="0"
    assert sql("select count(*) from visible_task_identity")=="0"
    sync=f"select sync_task_recovery('{batch}','{manifest}'::jsonb)"
    attempt(target,sync.replace("alpha","other"),"RECOVERY_MANIFEST")
    attempt(target,sync.replace("::jsonb)","::jsonb - 'blocks')"),"RECOVERY_MANIFEST")
    assert sql("select state from task_recovery")=="ISOLATED"
    # 在清理授权处制造故障，前面导入的阻断也必须一起回滚，隔离仍保持。
    sql("""create function fail_clear() returns trigger language plpgsql as $$
         begin raise exception 'TEST_CLEAR'; end; $$;
         create trigger fail_clear before delete on feature_grant for each row execute function fail_clear()""")
    attempt(target,sync,"TEST_CLEAR")
    assert sql("select count(*) from task_block")=="0"
    assert sql("select state from task_recovery")=="ISOLATED"
    assert sql("select count(*) from task_live_grant")=="0"
    sql("drop trigger fail_clear on feature_grant")
    assert sql(sync)==sql(sync)=="SYNCHRONIZED"
    assert sql("select count(*) from feature_grant")=="0"
    assert sql("select count(*) from visible_task_identity")=="0"
    sql(f"create role reviewer login password '{private[1]}'")
    sql("grant execute on function verify_task_recovery(uuid,text,text,text) to reviewer")
    reviewer=Database(private)
    reviewer.cmd[reviewer.cmd.index("nexus")]="reviewer"
    probe=f"select verify_task_recovery('{batch}','deleted','kept','audit-1')"
    attempt(target,probe,"RECOVERY_DENIED")
    sql("update task_recovery set valid_until=now()-interval '1 minute'")
    attempt(reviewer,probe,"RECOVERY_DENIED")
    sql("update task_recovery set valid_until=now()+interval '1 hour'")
    sql("insert into feature_grant values(1,'alpha','early','desk','TASK_READ',now()+interval '1 day',11)")
    attempt(reviewer,probe,"RECOVERY_DENIED")
    sql("delete from feature_grant where subject_ref='early'")
    attempt(reviewer,probe,"RECOVERY_DELTA_REQUIRED")
    sql(f"update task_recovery set delta_digest='{delta}'")
    attempt(reviewer,probe,"RECOVERY_DELTA_GAP")
    assert sql("select count(*) from visible_task_identity")=="0"
    transfer(target,"pg_restore","--single-transaction","--exit-on-error",str(archive)+".jan")
    sql("update task_recovery set delta_digest=repeat('f',64)")
    attempt(reviewer,probe,"RECOVERY_DELTA_CHANGED")
    sql(f"update task_recovery set delta_digest='{delta}'")
    attempt(reviewer,probe.replace("kept","missing"),"RECOVERY_PROBE")
    attempt(reviewer,probe.replace("deleted","kept"),"RECOVERY_PROBE")
    assert sql("select state from task_recovery")=="SYNCHRONIZED"
    assert sql("select count(*) from visible_task_identity")=="0"
    sql("update task_delivery_link set evidence_digest=repeat('f',64)")
    attempt(reviewer,probe,"RECOVERY_IMAGE")
    assert sql("select count(*) from visible_task_identity")=="0"
    sql("update task_delivery_link set evidence_digest=repeat('c',64)")
    sql("update task_cost_share set amount=4")
    attempt(reviewer,probe,"RECOVERY_IMAGE")
    sql("update task_cost_share set amount=5")
    assert attempt(reviewer,probe)=="VERIFIED"
    assert sql("select task_ref from visible_task_identity")=="kept"
    assert sql("select count(*) from task_live_grant")=="0"
    sql("insert into feature_grant values(1,'alpha','fresh','desk','TASK_READ',now()+interval '1 hour',10)")
    assert sql("select subject_ref from task_live_grant g for share of g")=="fresh"
    attempt(target,sync,"RECOVERY_MANIFEST")
    print("PASS cold restore, stale grant removal, pinned deletion list, independent probes and reissue")


if __name__=="__main__":
    with TemporaryDirectory() as tmp, temporary_database() as origin, temporary_database() as restored:
        verify(setup(origin),setup(restored),restored,Path(tmp)/"snapshot.dump")
