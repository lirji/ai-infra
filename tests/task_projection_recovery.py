"""在新建的临时库对满窗逐页验收、投影损坏与恢复做端到端回归。"""
import argparse
import json
import os
import time
import uuid
from pathlib import Path
from private_database import temporary_database
from rollup import Database
from task_ingest_capacity import generate
from task_value_cases import Value,run,digest,raw_digest

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("--windows",type=int,default=1,choices=range(1,21))
windows=parser.parse_args().windows
with temporary_database() as private:
    os.environ.update(TASK_DB_PORT=str(private[0]),TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=private[1])
    sql=Database(private).sql
    sql("""create table project(id int primary key,tenant text);insert into project values(1,'alpha');create table event_outbox(project int,topic text,reference text);""")
    for v in (58,59,60,61,64,66,68,69,70,72,75,76,78,81,82):
        p,=Path('control/src/main/resources/db/migration').glob(f'V{v}__*.sql')
        sql(p.read_text())
    for batch in range(windows):
        c=Value()
        c.setUp()
        try:
            # 每单十五步，两条事件一组。最后一次推理须另有送达依据。
            generate(c,batch,250,15)
            app=c.scope["app"]
            stream=str(uuid.uuid4())
            sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,active,page_required,stage_events)
                values('{stream}',1,'alpha','{app}','support-app','m1',true,true,true)""")
            domain=dict(c.scope,source="messaging",schema="task-delivery/1")
            rows=[]
            for index,link in enumerate(c.data["window"]["links"]):
                key=link["task"]
                record=dict(taskRef=key,receiptRef=f"{app}-ticket-{index}",requestId=link["request"],
                            operationRef=f"{app}-{key}-14",attempt=1,openVersion=1,closeVersion=2,
                            recipientRef="contact",deliveredAt=14,authorized=True)
                rows.append(record)
                c.data["outcomes"][index*2+1]["evidence"]=digest(dict(context=domain,receipt=record))
            pins=[raw_digest((c.root/"steps"/str(i)/"manifest.json").read_bytes()) for i in range(1,16)]
            c.spec["publication"]=dict(schema="task-publication/2",streamId=stream,batchRef="b1",
                 sequence=1,fromExclusive=0,throughInclusive=7500,previousDigest="0"*64,archiveRef="a1",pageDigests=pins)
            c.spec["delivery"]=dict(domain,cutoff=100,rows=rows)
            args=c.prepare()
            start=time.monotonic()
            assert run(*args,stage="RESUME")["acceptedPages"]==15
            result=run(*args,expected=0)
            assert result["counts"]["aiOnly"]==250 and result["decision"]=="REVIEW"
            assert run(*args,expected=0)==result
            d=time.monotonic()
            def projection():
                # 按稳定键排序，独立于修复器比较原修订、键集和每条完整投影。
                raw=sql(f"""select t.task_id,t.revision,encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex')
                       from task_timeline t join task_identity i on t.task_id=i.id
                       where i.app='{app}' order by t.task_id,t.revision""")
                keys=[tuple(line.split("|")[:2]) for line in raw.splitlines()]
                assert len(keys)==len(set(keys))==250
                return keys,raw_digest(raw.encode())
            before=projection()
            # 仅破坏临时实例中本应用的部分投影，核对前后差异和副作用数量。
            sql(f"""update task_timeline set steps='[]' where task_id in (select id from task_identity where app='{app}' order by task_ref limit 25)""")
            assert run(*args,projection_action="CHECK")["affected"]==25
            assert run(*args,projection_action="REBUILD")["affected"]==25
            assert run(*args,projection_action="CHECK")["affected"]==0
            assert projection()==before
            print(json.dumps(dict(window=batch+1,stagingPublishReplaySeconds=round(d-start,3),checkRepairCheckSeconds=round(time.monotonic()-d,3))),flush=True)
        finally:
            c.doCleanups()
    counts=dict(task_ingest_page=15,task_staged_event=7500,task_request_link=250,task_delivery_link=250,task_timeline=250,
                step_event=7500,event_outbox=1,task_projection_repair=1)
    for table,each in counts.items():
        actual=sql("select count(*) from "+table)
        assert int(actual)==windows*each,(table,actual)
    assert int(sql("select sum(affected) from task_projection_repair"))==25*windows
    print(f"PASS {15*windows} pages, {250*windows} tasks, {7500*windows} events, {25*windows} restored, {windows} publications")
