"""显式运行的大窗口验收。四个归档包，最终投影超过旧管道容量，只使用合成数据。"""
import os,time,uuid
from pathlib import Path
from task_value_cases import Value,run,digest,canonical,raw_digest
from task_ingest_capacity import generate
from private_database import temporary_database
from rollup import Database
import task_value
from task_steps import projection_digests
from unittest.mock import patch
c=Value()
c.setUp()
start=time.monotonic()
try:
    generate(c,0,250,160)
    for e in c.events:
        if e["kind"]=="CHECK":
            e.update(kind="RETRIEVAL",operationRef=e["operationRef"].ljust(126,'a'),
                  refs=dict(viewRef='v'*124,policyVersion='p'*124,evidenceSetRef='e'*124,authRevision=7))
    domain=dict(c.scope,source="messaging",schema="task-delivery/1")
    rows=[]
    for index,link in enumerate(c.data["window"]["links"]):
        key=link["task"]
        record=dict(taskRef=key,receiptRef=f"load-0-ticket-{index}",requestId=link["request"],
             operationRef=f"load-0-{key}-159",attempt=1,openVersion=1,closeVersion=2,
             recipientRef="contact",deliveredAt=14,authorized=True)
        rows.append(record)
        c.data["outcomes"][index*2+1]["evidence"]=digest(dict(context=domain,receipt=record))
    c.spec["delivery"]=dict(domain,cutoff=100,rows=rows)
    path,snapshot,_,project=c.prepare()
    stream=str(uuid.uuid4())
    folder=c.root/"steps"
    pins=[]
    packs=[]
    for k in range(1,5):
        root=folder/f"pack-{k}"
        root.mkdir()
        first=(k-1)*40+1
        last=k*40
        size=0
        for i in range(first,last+1):
            src=folder/str(i)
            pins.append(raw_digest((src/"manifest.json").read_bytes()))
            size+=sum(x.stat().st_size for x in src.iterdir())
            src.rename(root/str(i))
        pack=dict(archiveRef=f"a{k}",firstPage=first,lastPage=last,bytes=size,rows=20000,
                  previousDigest=packs[-1]["digest"] if packs else None)
        pack["digest"]=digest(dict(pack,pageDigests=pins[first-1:last]))
        packs.append(pack)
    print("input bytes", [p["bytes"] for p in packs],flush=True)
    assert sum(p['bytes'] for p in packs)>32*1024**2
    c.spec["publication"]=dict(schema="task-publication/4",streamId=stream,batchRef="batch",sequence=1,
                     fromExclusive=0,throughInclusive=80000,previousDigest="0"*64,archiveRef="archive",pageDigests=pins,packs=packs)
    tasks={r["task"]:r["created"] for r in c.data["window"]["tasks"]}
    c.spec["publication"]["projectionDigests"]=projection_digests(folder,c.spec["steps"],pins,packs,tasks)
    path.write_text(canonical(c.spec))
    args=path,snapshot,digest(c.spec),project
    baseline=run(*args)
    encode=task_value.projection_frames

    def measure(header,timeline):
        encoded=encode(header,timeline)
        print(header["action"],len(encoded),"bytes",round(time.monotonic()-start,1),flush=True)
        assert len(encoded)>32*1024**2
        return encoded

    with temporary_database() as private,patch.object(task_value,"projection_frames",measure):
        os.environ.update(TASK_DB_PORT=str(private[0]),TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=private[1])
        sql=Database(private).sql
        sql("""create table project(id int primary key,tenant text);insert into project values(1,'alpha');create table event_outbox(project int,topic text,reference text);""")
        for v in (58,59,60,61,64,66,68,69,70,72,75,76,78,79,81,82):
            file,=Path("control/src/main/resources/db/migration").glob(f"V{v}__*.sql")
            sql(file.read_text())
        sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,active,page_required,stage_events,pack_required,delta_required)
                   values('{stream}',1,'alpha','load-0','support-app','m1',true,true,true,true,true)""")
        # 本用例只测已启用路径的容量。真实切换前置条件由 task_packs 在另一实例验证。
        sql("""create table delta_today partition of task_delta_detail
            for values from (((now() at time zone 'UTC')::date)) to (((now() at time zone 'UTC')::date+1));
            update task_source_checkpoint set projection_mode='DELTA',daily_delta=true""")
        assert run(*args,stage="RESUME")["acceptedPages"]==160
        assert sql("select count(*) from delta_today")=="160"
        folder.rename(c.root/"offline")
        result=run(*args,expected=0)
        assert result==dict(baseline,revision=1)
        assert result["counts"]["aiOnly"]==250
        assert run(*args,expected=0)==result
        assert sql("select count(*) from task_staged_event")=="80000"
        assert sql("select count(*) from step_event")=="80000"
        assert sql("select count(*) from event_outbox")=="1"
        (c.root/"offline").rename(folder)
        assert run(*args,projection_action="CHECK")["affected"]==0
        print("PASS packed cold import and replay", round(time.monotonic()-start,1),flush=True)
finally:
    c.doCleanups()
