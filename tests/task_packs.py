"""跨归档包保留同一运行的步骤顺序，只在独立实例执行。"""
import os
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from private_database import temporary_database
from rollup import Database
from task_purge import attempt
from task_value_cases import Value,canonical,digest,raw_digest,run
from task_steps import StepProjection,validate_packs,projection_digests
import task_value


def verify(db,case,incremental=False):
    sql=db.sql
    sql("""create table project(id int primary key,tenant text); insert into project values(1,'alpha');
        create table event_outbox(project int,topic text,reference text)""")
    for v in (58,59,60,61,64,66,68,69,70,72,75,76,78,79,81,82):
        migration,=Path("control/src/main/resources/db/migration").glob(f"V{v}__*.sql")
        sql(migration.read_text())
    stream=str(uuid4())
    sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,
            active,page_required,stage_events,pack_required)
            values('{stream}',1,'alpha','support','support-app','m1',true,true,true,true)""")
    case.delivery_sample()
    manifest,snapshot,_,project=case.prepare(page_size=1)
    folder=case.root/"steps"
    pins=[raw_digest((folder/str(i)/"manifest.json").read_bytes()) for i in (1,2)]
    pub=case.spec["publication"]=dict(schema="task-publication/2",streamId=stream,batchRef="batch",
        sequence=1,fromExclusive=0,throughInclusive=2,previousDigest="0"*64,archiveRef="archive",pageDigests=pins)

    def entry():
        manifest.write_text(canonical(case.spec))
        return manifest,snapshot,digest(case.spec),project

    case.assertRaises(ValueError,run,*entry(),stage=1)
    packs=[]
    for i,pin in enumerate(pins,1):
        root=folder/f"pack-{i}"
        root.mkdir()
        (folder/str(i)).rename(root/str(i))
        size=sum(f.stat().st_size for f in (root/str(i)).iterdir())
        pack=dict(archiveRef=f"a{i}",firstPage=i,lastPage=i,bytes=size,rows=1,
                  previousDigest=packs[-1]["digest"] if packs else None)
        pack["digest"]=digest(dict(pack,pageDigests=[pin]))
        packs.append(pack)
    pub.update(schema="task-publication/3",packs=packs)
    for change in (dict(firstPage=1),dict(archiveRef="a1"),dict(previousDigest="a"*64),
                   dict(bytes=33554433),dict(rows=2),dict(digest="0"*64)):
        case.assertRaises(ValueError,validate_packs,[packs[0],dict(packs[1],**change)],pins,2)
    # 即便重新固定了错误字节数，最后一页仍不能登记成功。
    invalid=dict(packs[0],bytes=packs[0]["bytes"]+1)
    invalid.pop("digest")
    invalid["digest"]=digest(dict(invalid,pageDigests=pins[:1]))
    last=dict(packs[1],previousDigest=invalid["digest"])
    last.pop("digest")
    last["digest"]=digest(dict(last,pageDigests=pins[1:]))
    pub["packs"]=[invalid,last]
    validate_packs(pub["packs"],pins,2)
    case.assertRaises(ValueError,run,*entry(),stage=1)
    assert sql("select count(*) from task_ingest_page")=="0"
    pub["packs"]=packs
    args=entry()
    if incremental:
        sql("update task_source_checkpoint set delta_required=true")
        case.assertRaises(ValueError,run,*args,stage=1)
        state=StepProjection({"t42":1})
        deltas=[digest(state.page([event],i,pins[i-1])) for i,event in enumerate(case.events,1)]
        assert projection_digests(folder,case.spec["steps"],pins,packs,{"t42":1})==deltas
        pub.update(schema="task-publication/4",projectionDigests=["0"*64,deltas[1]])
        case.assertRaises(ValueError,run,*entry(),stage=1)
        assert sql("select count(*) from task_ingest_page")=="0"
        pub["projectionDigests"]=deltas
        args=entry()
        baseline=run(*args)
        sql("alter table task_projection_delta add constraint fail_test check(false)")
        case.assertRaises(ValueError,run,*args,stage=1)
        assert sql("select count(*) from task_staged_event")=="0"
        assert sql("select count(*) from task_ingest_page")=="0"
        sql("alter table task_projection_delta drop constraint fail_test")
        sql("update task_source_checkpoint set scheduled=true")
        case.assertRaises(ValueError,run,*args,stage=1)
        def schedule(op,n):
            assert sql(f"select enqueue_task_work('{uuid4()}','{stream}','{args[2]}','{op}',{n},now()+interval '1 hour')")=="WAITING"
            kind="IMPORT" if op in ("STAGE","APPEND") else "REPAIR"
            return patch.dict(os.environ,TASK_WORK_LEASE=sql(f"select token from claim_task_work('{kind}')"))
        with schedule("STAGE",1):
            sql("""create function inject_expiry() returns trigger language plpgsql as $$
                 begin update task_work set expires=now() where state='RUNNING'; return new; end $$;
                 create trigger lose_lease after insert on task_ingest_page for each row execute function inject_expiry()""")
            case.assertRaises(ValueError,run,*args,stage=1)
            assert sql("select count(*) from task_ingest_page")=="0"
            sql("drop trigger lose_lease on task_ingest_page")
            assert run(*args,stage=1)["page"]==1
            case.assertRaises(ValueError,run,*args,stage=2)
        assert sql("select state from task_work")=="DONE"
    else:
        assert run(*args,stage=1)["page"]==1
    first=folder/"pack-1"
    offline=case.root/"offline"
    first.rename(offline)
    if not incremental:
        assert run(*args,stage="RESUME")["acceptedPages"]==2
    if incremental:
        with schedule("STAGE",2):
            assert run(*args,stage="RESUME")["acceptedPages"]==2
        sql("update task_source_checkpoint set scheduled=false")
        assert sql("select count(*) from task_projection_delta")=="2"
        second=folder/"pack-2"
        second.rename(case.root/"offline2")
        case.assertRaises(ValueError,run,*args,expected=0)
        offline.rename(first)
        (case.root/"offline2").rename(second)
        # 完整性校验不允许使用库中自报的新摘要。
        sql("""create table saved_delta as select * from task_projection_delta;
            update task_projection_delta set payload='{}',digest=encode(sha256(convert_to('{}','UTF8')),'hex')
            where page_no=2""")
        case.assertRaises(ValueError,run,*args,expected=0)
        assert sql("select count(*) from task_timeline")=="0"
        sql("update task_projection_delta d set payload=s.payload,digest=s.digest from saved_delta s where d.page_no=s.page_no")
        # 首次发布前模拟工单帧截断及多余字节。临时数据、发布位点与待发消息都不能遗留。
        encode=task_value.projection_frames
        for fault in (lambda buf:buf[:-1],lambda buf:buf+b"x"):
            with patch.object(task_value,"projection_frames",lambda h,t:fault(encode(h,t))):
                case.assertRaises(ValueError,run,*args,expected=0)
            assert sql("select count(*) from event_outbox")=="0"
            assert sql("select next_sequence from task_source_checkpoint")=="1"
        sql("update task_source_checkpoint set scheduled=true")
        with schedule("APPEND",0):
            assert run(*args,expected=0)==dict(baseline,revision=1)
        with schedule("APPEND",0):
            assert run(*args,expected=0)==dict(baseline,revision=1)
        with schedule("CHECK",0):
            run(*args,projection_action="CHECK")
        assert sql("select count(*) from task_work where state='DONE'")=="5"
        sql("update task_source_checkpoint set scheduled=false")

        def compare():
            return run(*args,projection_action="COMPARE")

        def switch(generation,mode,sequence):
            return f"select switch_task_projection('{stream}',{generation},'{mode}',{sequence},'{uuid4()}')"

        assert compare()["decision"]==compare()["decision"]=="REVIEW"
        assert sql("select count(*) from task_projection_comparison")=="1"
        attempt(db,switch(1,"DELTA",1),"PROJECTION_NOT_READY")
        pub.update(batchRef="b2",sequence=2,fromExclusive=2,throughInclusive=4,previousDigest=args[2])
        args=entry()
        sql("update task_source_checkpoint set daily_delta=true")
        case.assertRaises(ValueError,run,*args,stage=1)
        assert sql("select count(*) from task_ingest_page where sequence_no=2")=="0"
        bounds="for values from (((now() at time zone 'UTC')::date)) to (((now() at time zone 'UTC')::date+1))"
        sql("create table delta_today partition of task_delta_detail "+bounds)
        assert run(*args,stage="RESUME")["acceptedPages"]==2
        assert sql("select count(*) from delta_today")=="2"
        sql("alter table task_delta_detail detach partition delta_today")
        assert run(*args,stage="STATUS")["acceptedPages"]==0
        case.assertRaises(ValueError,run,*args,stage=1)
        case.assertRaises(ValueError,run,*args,expected=1)
        assert sql("select next_sequence from task_source_checkpoint")=="2"
        sql("alter table task_delta_detail attach partition delta_today "+bounds)
        assert run(*args,stage=1)["page"]==1
        assert sql("select count(*) from task_projection_delta where payload is null")=="2"
        assert run(*args,expected=1)["revision"]==2
        assert compare()["matched"]
        activate=switch(1,"DELTA",2)
        assert sql(activate)==sql(activate)=="2"
        attempt(db,switch(1,"DELTA",2),"PROJECTION_CONFLICT")
        pub.update(batchRef="b3",sequence=3,fromExclusive=4,throughInclusive=6,previousDigest=args[2])
        args=entry()
        baseline=run(*args)
        assert run(*args,stage="RESUME")["acceptedPages"]==2
        folder.rename(offline)
        assert run(*args,expected=2)==dict(baseline,revision=3)
        assert run(*args,expected=2)==dict(baseline,revision=3)
        case.assertRaises(ValueError,run,*args,projection_action="REBUILD")
        offline.rename(folder)
        assert run(*args,projection_action="CHECK")["affected"]==0
        assert sql("select count(*) from event_outbox")=="3"
        # 只损坏最新修订。比对留证后自动回退，原件修复不重发消息。
        sql("update task_timeline set steps='[]' where revision=(select max(revision) from task_timeline)")
        result=compare()
        assert result["decision"]=="HOLD" and result["affected"]==1
        assert sql("select projection_mode,projection_generation from task_source_checkpoint")=="ARCHIVE|3"
        assert sql(activate)=="2"
        assert sql("select count(*) from task_projection_switch")=="2"
        assert run(*args,projection_action="REBUILD")["affected"]==1
        assert sql("select count(*) from event_outbox")=="3"
        attempt(db,switch(3,"DELTA",3),"PROJECTION_NOT_READY")
        sql("select block_task(1,'alpha','support','t42',gen_random_uuid(),1)")
        case.assertRaises(ValueError,run,*args,expected=2)
        print("PASS deltas, framed rollback, two comparisons, offline publication, demotion and blocking")
        return
    case.assertRaises(ValueError,run,*args,expected=0)
    assert sql("select count(*) from task_timeline")=="0"
    first.symlink_to(offline,target_is_directory=True)
    case.assertRaises(ValueError,run,*args,expected=0)
    first.unlink()
    offline.rename(first)
    result=run(*args,expected=0)
    assert result["counts"]["aiOnly"]==1 and result["counts"]["steps"]==1
    assert run(*args,expected=0)==result
    assert run(*args,projection_action="CHECK")["affected"]==0
    assert sql("select count(*) from task_staged_event")=="2"
    assert sql("select count(*) from event_outbox")=="1"
    print("PASS packed stream, offline resume, digest coverage, byte mismatch and one publication")


def exercise(incremental):
    with temporary_database() as private:
        os.environ.update(TASK_DB_PORT=str(private[0]),TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=private[1])
        case=Value()
        case.setUp()
        try:
            verify(Database(private),case,incremental)
        finally:
            case.doCleanups()


if __name__=="__main__":
    exercise(True)
    exercise(False)
