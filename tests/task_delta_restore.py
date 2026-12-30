"""用独立临时库和前一天的固定收据验证分区恢复，不复制来源权限。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from private_database import temporary_database
from rollup import Database
from task_cold_recovery import transfer
from task_purge import attempt


def setup(private,stream):
    db=Database(private)
    sql=db.sql
    sql("create table project(id int primary key,tenant text);insert into project values(1,'alpha')")
    for v in (58,59,60,61,66,68,69,70,72,75,76,78,81,82):
        file,=Path("control/src/main/resources/db/migration").glob(f"V{v}__*.sql")
        sql(file.read_text())
    sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,
        active,page_required,stage_events,pack_required,delta_required,daily_delta)
        values('{stream}',1,'alpha','support','app','v1',true,true,true,true,true,true);
        insert into task_ingest_page(stream_id,sequence_no,input_digest,page_no,page_ref,page_digest,
            through_offset,row_count,byte_count)
          select '{stream}',1,repeat('a',64),i,i::text,repeat('b',64),i,1,1 from generate_series(1,2) i;
        create table delta_history partition of task_delta_detail for values from ('2025-01-01') to ('2025-01-02');
        insert into task_projection_delta(stream_id,sequence_no,page_no,digest,received_day)
          select '{stream}',1,i,encode(sha256(convert_to(i::text,'UTF8')),'hex'),'2025-01-01'
          from generate_series(1,2) i""")
    return db


def verify(origin,target,stream,path):
    manifest="select task_delta_manifest('2025-01-01')"
    replay=f"select save_task_delta('{stream}',1,1,'1',digest) from task_projection_delta where page_no=1"
    origin.sql("insert into task_delta_detail select received_day,stream_id,sequence_no,page_no,digest,page_no::text from task_projection_delta")
    pin=origin.sql(manifest)
    assert pin.startswith("2/") and origin.sql(replay)=="1"
    assert origin.sql(replay.replace("'1',digest","'2',digest"))=="0"
    transfer(origin,"pg_dump","-Fc","-f",path,"-t","delta_history")
    attempt(target,manifest,"TASK_DELTA_INCOMPLETE")
    assert target.sql(replay)=="0"
    transfer(target,"pg_restore","--single-transaction","--exit-on-error",path)
    assert target.sql(manifest)==pin and target.sql(replay)=="1"
    attempt(target,"update task_delta_detail set payload='0' where page_no=1","check constraint")
    target.sql("delete from task_delta_detail where page_no=2")
    attempt(target,manifest,"TASK_DELTA_INCOMPLETE")
    print("PASS independent daily archive restore, pinned manifest, cross-day replay, missing detail and tampering")


if __name__=="__main__":
    stream=str(uuid4())
    with TemporaryDirectory() as tmp, temporary_database() as a, temporary_database() as b:
        verify(setup(a,stream),setup(b,stream),stream,Path(tmp)/"day.dump")
