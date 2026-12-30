"""独立临时库复验分页断点、并发、事务回滚及按原版本重建。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from private_database import temporary_database
from rollup import Database
from task_value_cases import Value,run,raw_digest
import os
import json
import subprocess
import sys


def verify(db,case):
    sql=db.sql
    sql("""create table project(id int primary key,tenant text); insert into project values(1,'alpha');
           create table event_outbox(project int,topic text,reference text);""")
    for version in (58,59,60,61,64,66,68,69,70,72,75,76,78,81,82):
        file,=Path("control/src/main/resources/db/migration").glob(f"V{version}__*.sql")
        sql(file.read_text())
    stream="00000000-0000-4000-8000-000000000177"
    sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,active,page_required,stage_events)
         values('{stream}',1,'alpha','support','support-app','m1',true,true,true)""")
    case.delivery_sample()
    case.prepare(page_size=1)
    folder=case.root/"steps"
    pins=[raw_digest((folder/str(i)/"manifest.json").read_bytes()) for i in (1,2)]
    publication=case.spec["publication"]=dict(schema="task-publication/2",streamId=stream,batchRef="batch",
        sequence=1,fromExclusive=0,throughInclusive=2,previousDigest="0"*64,archiveRef="archive",pageDigests=pins)
    args=case.prepare(page_size=1)

    def cli(option,expected=0):
        spec,snapshot,pin,project=args
        result=subprocess.run([sys.executable,"-B","scripts/task_value.py",str(spec),str(snapshot),
                "--pin",pin,"--project",str(project),option],capture_output=True,timeout=45)
        assert result.returncode==expected,(result.returncode,result.stdout)
        return json.loads(result.stdout)

    def rejected(**options):
        case.assertRaises(ValueError,run,*args,**options)

    assert cli("--page-status",1)["acceptedPages"]==0
    rejected(stage=2)
    rejected(expected=0)
    assert sql("select count(*) from task_ingest_page")=="0"
    # 首批只有第一页到达。并发接收并在新进程中继续，不能提前写入业务投影。
    (folder/"2").rename(case.root/"waiting")
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda _:run(*args,stage=1)["page"],range(2)))==[1,1]
    assert sql("select count(*) from task_ingest_page")=="1"
    assert sql("select count(*) from task_timeline")=="0"
    assert sql("select page_no,row_no,event_id,event_sequence from task_staged_event")=="1|1|e1|1"
    assert run(*args,stage="STATUS")["nextPage"]==2
    (case.root/"waiting").rename(folder/"2")
    rejected(expected=0)
    publication["archiveRef"]="changed"
    case.assertRaises(ValueError,run,*case.prepare(page_size=1),stage=2)
    case.assertRaises(ValueError,run,*case.prepare(page_size=1),stage="STATUS")
    publication["archiveRef"]="archive"
    assert case.prepare(page_size=1)==args
    sql("update task_source_checkpoint set active=false")
    rejected(stage=2)
    sql("update task_source_checkpoint set active=true")
    # 前页流尾、运行归属和唯一事件号发生冲突时，本页的收据和指纹必须一起回滚。
    for change in ("event_sequence=3","run_ref='other'","event_id='e2'"):
        sql("update task_staged_event set "+change)
        rejected(stage=2)
        assert sql("select count(*) from task_ingest_page")=="1"
        assert sql("select count(*) from task_staged_event")=="1"
        sql("update task_staged_event set event_sequence=1,run_ref='run',event_id='e1'")
    assert cli("--resume-pages")["acceptedPages"]==2
    assert sql("select count(*) from task_staged_event")=="2"
    # 即使原件仍完好，封口也不能忽略已登记事件的缺失或异值。
    saved_fp=sql("select fingerprint from task_staged_event where page_no=2")
    sql("update task_staged_event set fingerprint=repeat('0',64) where page_no=2")
    rejected(expected=0)
    rejected(stage=2)
    sql(f"update task_staged_event set fingerprint='{saved_fp}' where page_no=2")
    assert sql("select count(*) from task_value_snapshot")=="0"
    assert run(*args,stage="RESUME")["nextPage"] is None
    data=folder/"1/events.jsonl"
    original=data.read_bytes()
    data.write_bytes(original+b" ")
    rejected(expected=0)
    data.write_bytes(original)
    # 故意使待发事件写入失败，验收水位和所有投影必须一起回滚。
    sql("alter table event_outbox add constraint no_events check (false)")
    with case.assertRaisesRegex(ValueError,"TASK_DB_CONSTRAINT"):
        run(*args,expected=0)
    assert run(*args,stage="STATUS")["publishedRevision"] is None
    assert sql("select next_sequence,through_offset from task_source_checkpoint")=="1|0"
    for table in ("task_projection_seal","task_value_snapshot","task_identity","task_source_batch","step_event"):
        assert sql(f"select count(*) from {table}")=="0"
    sql("alter table event_outbox drop constraint no_events")
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda _:run(*args,expected=0)["revision"],range(2)))==[1,1]
    assert run(*args,stage=1)["page"]==1
    # 即使归档步骤暂时离线，也可在原范围查明提交结果，不触发重新投递。
    folder.rename(case.root/"offline")
    status=cli("--page-status")
    assert status["decision"]=="PUBLISHED" and status["publishedRevision"]==1
    assert run(*args,stage="RESUME")==status
    (case.root/"offline").rename(folder)
    assert sql("select count(*) from task_delivery_link")=="1"
    assert sql("select count(*) from event_outbox")=="1"
    assert sql("select next_sequence,through_offset from task_source_checkpoint")=="2|2"
    def check():
        return run(*args,projection_action="CHECK")
    def rebuild():
        return run(*args,projection_action="REBUILD")["affected"]
    saved=sql("select row_to_json(t)::text from task_timeline t")
    assert check()["affected"]==0
    for damage in ("update task_timeline set steps='[]',complete=false","delete from task_timeline"):
        sql(damage)
        assert check()["decision"]=="HOLD"
        if damage.startswith("update"):
            sql("alter table task_projection_repair add constraint no_repair check(false)")
            assert cli("--rebuild-projection",2)["reasonCodes"]==["TASK_DB_CONSTRAINT"]
            assert sql("select steps from task_timeline")=="[]"
            sql("alter table task_projection_repair drop constraint no_repair")
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(lambda _:rebuild(),range(2)))==[0,1]
        assert sql("select row_to_json(t)::text from task_timeline t")==saved
    assert sql("select count(*) from task_projection_repair")=="2"
    assert sql("select count(*) from event_outbox")=="1"
    assert sql("select count(*) from task_value_snapshot")=="1"
    assert sql("select count(*) from task_source_batch")=="1"
    sql("update task_delivery_link set receipt_ref='changed'")
    rejected(projection_action="REBUILD")
    sql("update task_delivery_link set receipt_ref='ticket'")
    prior=sql("select payload_digest from step_event where event_id='e1'")
    sql("update task_timeline set steps='[]';update step_event set payload_digest=repeat('a',64) where event_id='e1'")
    rejected(projection_action="REBUILD")
    assert sql("select steps from task_timeline")=="[]"
    sql(f"update step_event set payload_digest='{prior}' where event_id='e1'")
    assert cli("--check-projection",1)["affected"]==1
    sql("select block_task(1,'alpha','support','t42',gen_random_uuid(),1)")
    rejected(stage=1)
    rejected(stage="STATUS")
    rejected(expected=0)
    rejected(projection_action="CHECK")
    rejected(projection_action="REBUILD")


def boundary(db,case):
    """501 条跨页导入。两个解释器竞争第一页，末页提交后丢响应再按原号恢复。"""
    from unittest.mock import patch
    import task_value
    stream="00000000-0000-4000-8000-000000000178"
    from task_ingest_capacity import generate
    generate(case,9,1,250)
    sql=db.sql
    sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,active,page_required,stage_events)
         values('{stream}',1,'alpha','load-9','support-app','m1',true,true,true)""")
    case.events.append(dict(case.events[0],sequence=501,eventId="501",stepRef="501",operationRef="501"))
    case.prepare()
    folder=case.root/"steps"
    pins=[raw_digest((folder/str(i)/"manifest.json").read_bytes()) for i in (1,2)]
    case.spec["publication"]=dict(schema="task-publication/2",streamId=stream,batchRef="edge",
        sequence=1,fromExclusive=0,throughInclusive=501,previousDigest="0"*64,archiveRef="edge",pageDigests=pins)
    args=case.prepare()
    spec,snapshot,pin,project=args
    def stage(_):
        return subprocess.run([sys.executable,"-B","scripts/task_value.py",str(spec),str(snapshot),
            "--pin",pin,"--project",str(project),"--stage-page","1"],capture_output=True,timeout=50)
    with ThreadPoolExecutor(2) as pool:
        for attempt in pool.map(stage,range(2)):
            assert attempt.returncode==0,(attempt.stdout,attempt.stderr)
    where=f" where stream_id='{stream}'"
    assert sql("select count(*) from task_staged_event"+where)=="500"
    data=folder/"2/events.jsonl"
    raw=data.read_bytes()
    data.unlink()
    case.assertRaises((OSError,ValueError),run,*args,stage=2)
    data.write_bytes(raw.replace(b'"501"',b'"502"'))
    case.assertRaises(ValueError,run,*args,stage=2)
    assert run(*args,stage="STATUS")["nextPage"]==2
    data.write_bytes(raw)
    execute=subprocess.run
    def lose_reply(*cmd,**kwargs):
        result=execute(*cmd,**kwargs)
        if result.returncode==0 and b'"action":"STAGE"' in kwargs["input"]:
            raise subprocess.TimeoutExpired("java",35)
        return result
    with patch.object(task_value.subprocess,"run",lose_reply),case.assertRaisesRegex(ValueError,"TASK_COMMIT_UNKNOWN"):
        run(*args,stage=2)
    assert run(*args,stage="STATUS")["acceptedPages"]==2
    assert run(*args,stage=2)["page"]==2
    assert sql("select count(*),count(distinct event_id),max(row_no) from task_staged_event"+where)=="501|501|500"
    assert sql("select count(*) from task_ingest_page"+where)=="2"


if __name__=="__main__":
    with temporary_database() as private:
        port,password=private
        os.environ.update(TASK_DB_PORT=str(port),TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=password)
        case=Value()
        case.setUp()
        try:
            verify(Database(private),case)
            other=Value()
            other.setUp()
            try:
                boundary(Database(private),other)
            finally:
                other.doCleanups()
        finally:
            case.doCleanups()
    print("PASS page checkpoints, atomic publication, exact revision recovery and blocked replay")
