"""两个独立 JVM 同时追加同一份核算。仅访问新建的临时库。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shutil import which
from subprocess import run as execute
import os

from private_database import temporary_database
from task_value_cases import Value, run

psql = which("psql") or "/opt/homebrew/opt/libpq/bin/psql"
with temporary_database() as (port, password):
    os.environ.update(TASK_DB_PORT=str(port), TASK_DB_USER="nexus", TASK_DB_PASSWORD=password, TASK_DB_NAME="postgres")

    def sql(statement):
        return execute([psql, "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "nexus", "-h", "127.0.0.1",
                        "-p", str(port), "postgres"], env=dict(os.environ, PGPASSWORD=password),
                       text=True, input=statement, stdout=-1, check=True).stdout.strip()

    sql("create table project(id int primary key,tenant text); insert into project values(1,'alpha');")
    sql(Path("control/src/main/resources/db/migration/V58__task_value.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V60__task_timeline.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V61__task_request_link.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V66__task_block.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V68__task_source_checkpoint.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V69__task_page_receipts.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V59__feature_grant.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V70__task_delivery_link.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V72__task_recovery.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V75__task_staged_events.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V76__task_packs.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V78__task_projection_delta.sql").read_text())
    sql("create table event_outbox(project int,topic text,reference text)")
    case = Value()
    case.setUp()
    try:
        args = case.prepare()
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(lambda _: run(*args, expected=0)["revision"], range(2))) == [1, 1]
        assert sql("select count(*) from task_request_link") == "1"
        sql("""insert into task_recovery(recovery_id,project,tenant_ref,app,image_revision,control_revision,
              image_digest,manifest_digest,valid_until) select gen_random_uuid(),project,tenant_ref,app,1,2,
              repeat('a',64),repeat('b',64),now()+interval '1 hour' from task_identity limit 1""")
        case.assertRaises(ValueError,run,*args,expected=0)
        sql("delete from task_recovery")
        other = Value()
        other.setUp()
        try:
            # 改变任务、时间窗、流和事件号，唯一冲突只来自同一请求。
            other.snapshot["manifest"]["end"] = other.data["window"]["end"] = 51
            for row in other.data["window"]["tasks"] + other.data["window"]["links"] + other.data["outcomes"]:
                row["task"] = "other"
            for event in other.events:
                event.update(taskRef="other", streamRef="other", eventId="x"+event["eventId"])
            other.assertRaises(ValueError,run,*other.prepare(),expected=0)
            assert sql("select count(*) from task_identity") == "1"
            assert sql("select count(*) from task_value_snapshot") == "1"
        finally:
            other.doCleanups()
        case.spec["finance"] = None
        args = case.prepare()
        case.assertRaises(ValueError, run, *args, expected=0)
        assert run(*args, expected=1)["revision"] == 2
        assert sql("select count(*) from step_event") == "2"
        assert sql("select count(*) from task_timeline") == "2"
        sql("insert into task_block select project,tenant_ref,app,task_ref,gen_random_uuid(),1,now() from task_identity")
        case.assertRaises(ValueError,run,*args,expected=1)
        assert sql("select count(*) from visible_task_identity")=="0"
        sql("delete from task_block")  # 仅重置临时样本，继续独立检查历史冲突
        case.events[-1]["occurredAt"] = 16
        case.assertRaises(ValueError, run, *case.prepare(), expected=2)
        assert sql("select count(*) from task_timeline") == "2"
        case.events.pop()
        case.assertRaises(ValueError, run, *case.prepare(), expected=2)
        assert sql("select count(*) from task_timeline") == "2"
        args = case.prepare()
        sql("update project set tenant='other';")
        case.assertRaises(ValueError, run, *args, expected=2)
        assert sql("select report->>'decision' from task_value_snapshot order by revision") == "REVIEW\nHOLD"

        # 旧应用切到受控封包后，完整窗投影、位点和提交回执只能同时成功。
        sql("update project set tenant='alpha'")
        stream="00000000-0000-4000-8000-000000000101"
        sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,active)
             values('{stream}',1,'alpha','support','support-app','m1',true)""")
        publisher=Value()
        publisher.setUp()
        try:
            publisher.assertRaises(ValueError,run,*publisher.prepare(),expected=2)
            publication=publisher.spec["publication"]=dict(schema="task-publication/1",streamId=stream,batchRef="b1",
                    sequence=1,fromExclusive=0,throughInclusive=2,previousDigest="0"*64,archiveRef="archive1")
            initial=publisher.prepare()
            first_pin=initial[2]
            with ThreadPoolExecutor(max_workers=2) as pool:
                assert list(pool.map(lambda _: run(*initial,expected=2)["revision"],range(2)))==[3,3]
            publication.update(sequence=3,fromExclusive=2,throughInclusive=4,previousDigest=first_pin,batchRef="b2")
            publisher.assertRaises(ValueError,run,*publisher.prepare(),expected=3)
            publication.update(sequence=2,batchRef="b1")
            publisher.assertRaises(ValueError,run,*publisher.prepare(),expected=3)
            assert sql("select next_sequence,through_offset from task_source_checkpoint")=="2|2"
            assert sql("select count(*) from task_value_snapshot")=="3"
            publication.update(batchRef="b2",previousDigest="a"*64)
            publisher.assertRaises(ValueError,run,*publisher.prepare(),expected=3)
            publication.update(previousDigest=first_pin)
            assert run(*publisher.prepare(),expected=3)["revision"]==4
            publication.update(sequence=1,fromExclusive=0,throughInclusive=2,previousDigest="0"*64,batchRef="b1")
            assert run(*publisher.prepare(),expected=2)["revision"]==3
            assert sql("select count(*) from task_source_batch")=="2"
            assert sql("select next_sequence,through_offset from task_source_checkpoint")=="3|4"
        finally:
            publisher.doCleanups()
    finally:
        case.doCleanups()
print("PASS concurrent replay, stale revision, project reassignment and historical value")
