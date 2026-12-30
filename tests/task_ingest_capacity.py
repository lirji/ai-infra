"""隔离合成工单导入压测。仅连接临时 PostgreSQL，不访问常驻服务。"""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import time
import sys
from unittest.mock import patch

from private_database import temporary_database
from task_value_cases import Value, run
from task_pressure import PressureSampler, digest, inspect
from uuid import uuid4
from threading import Thread


def generate(case, batch, size, steps):
    """一个完整来源窗口包括每单两次状态变更、一次推理和若干只读检查。"""
    app=f"load-{batch}"
    window=case.data["window"]
    case.snapshot["manifest"]["app"]=window["app"]=case.scope["app"]=app
    task,=window["tasks"]
    link,=window["links"]
    usage,=case.data["usage"]
    outcomes=case.data["outcomes"]
    start,end=case.events
    case.events=[]
    window.update(tasks=[],links=[])
    case.data.update(usage=[],outcomes=[])
    for index in range(size):
        name=f"task-{index}"
        request=f"00000000-0000-4000-8000-{batch*size+index:012d}"
        window["tasks"].append(dict(task,task=name,app=app))
        window["links"].append(dict(link,task=name,app=app,request=request))
        case.data["usage"].append(dict(usage,id=request))
        case.data["outcomes"].extend(dict(r,task=name,app=app,id=name+"-"+r["id"]) for r in outcomes)
        for step in range(steps):
            key=f"{app}-{name}-{step}"
            for offset,base in enumerate((start,end),1):
                inference=step==steps-1
                refs=({"requestId":request,"delivery":"DELIVERED"} if offset==2 else {}) if inference else {"checkRef":key}
                case.events.append(dict(base,app=app,streamRef=app+name,taskRef=name,stepRef=key,operationRef=key,
                                        sequence=step*2+offset,eventId=f"{key}-{offset}",refs=refs,
                                        occurredAt=(11 if offset==1 else 13) if inference else 11,
                                        kind="INFERENCE" if inference else "CHECK"))
    return case.prepare()


def measure(rounds,size,steps,minutes=0):
    psql=shutil.which("psql") or "/opt/homebrew/opt/libpq/bin/psql"
    timings=[]
    with temporary_database() as (port,password), patch.dict(os.environ,TASK_DB_PORT=str(port),
            TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=password):
        def sql(query):
            return subprocess.check_output([psql,"-XAtq","-v","ON_ERROR_STOP=1","-U","nexus","-h","127.0.0.1",
                "-p",str(port),"postgres"],input=query,text=True,env=dict(os.environ,PGPASSWORD=password)).strip()
        sql("create table project(id int primary key,tenant text); insert into project values(1,'alpha');")
        for migration in ("V58__task_value","V60__task_timeline","V61__task_request_link","V62__task_page","V64__task_reconcile_indexes","V66__task_block","V68__task_source_checkpoint","V69__task_page_receipts","V59__feature_grant","V70__task_delivery_link","V72__task_recovery","V75__task_staged_events","V76__task_packs","V78__task_projection_delta"):
            sql(Path("control/src/main/resources/db/migration/"+migration+".sql").read_text())
        # 以压测启动为相对零点。未完成的窗口保留在途，计数单位为事件，耗时单位为每次提交毫秒。
        meter=PressureSampler("ingest",str(uuid4()))
        def sample(at):
            return meter.sample(at,shutil.disk_usage(os.environ.get("TMPDIR","/tmp")))
        if minutes:
            plan=dict(schema="task-pressure/1",start=0,minutes=minutes,nodes=["ingest"],unit="EVENT",p95LimitMs=30000)
            origin=time.monotonic()
            rows=[sample(0)]
            def collect():
                for at in range(60,minutes*60+1,60):
                    time.sleep(max(0,origin+at-time.monotonic()))
                    if time.monotonic()-origin-at<1:
                        rows.append(sample(at))
            sampler=Thread(target=collect,daemon=True)
            sampler.start()
        for batch in range(rounds):
            case=Value()
            case.setUp()
            try:
                args=generate(case,batch,size,steps)
                meter.send(len(case.events))
                start=time.monotonic()
                result=run(*args,expected=0)
                timings.append(time.monotonic()-start)
                meter.settle("confirmed",len(case.events),round(timings[-1]*1000))
                if (batch+1)%25==0:
                    print(f"已导入 {batch+1}/{rounds} 窗，最近一窗 {timings[-1]:.3f} 秒",file=sys.stderr,flush=True)
                assert result["revision"]==1 and result["counts"]["aiOnly"]==size
                assert result["counts"]["steps"]==size*steps and result["decision"]=="REVIEW"
                if batch==0:
                    meter.send(len(case.events))
                    replay_start=time.monotonic()
                    assert run(*args,expected=0)==result
                    meter.settle("replayed",len(case.events),round((time.monotonic()-replay_start)*1000))
            finally:
                case.doCleanups()
        tasks=rounds*size
        events=tasks*steps*2
        assert sql("select count(*) from task_request_link")==str(tasks)
        assert sql("select count(*) from task_timeline")==str(tasks)
        assert sql("select count(*) from step_event")==str(events)
        storage=int(sql("""select sum(pg_total_relation_size(relid)) from pg_stat_user_tables
                         where relname in ('task_identity','task_request_link','task_timeline','step_event','task_value_snapshot')"""))
        report=dict(profile="isolated-cold-jvm",rounds=rounds,tasks=tasks,events=events,storageBytes=storage,
                    eventsPerSecond=round(events/sum(timings),2),batchMs=[round(v*1000) for v in timings],
                    batchP95Ms=round(sorted(timings)[math.ceil(rounds*.95)-1]*1000) if rounds>=20 else None)
        report["counters"]={k:meter.state[k] for k in ("sent","confirmed","replayed","isolated","pending")}
        assert meter.state["confirmed"]==events and meter.state["sent"]==events+size*steps*2
        if minutes:
            sampler.join()
            samples=dict(schema="task-pressure-samples/1",plan=digest(plan),rows=rows)
            report.update(plan=plan,samples=samples,pressure=inspect(plan,samples))
        return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds",type=int,default=1)
    parser.add_argument("--tasks",type=int,default=20)
    parser.add_argument("--steps",type=int,default=15)
    parser.add_argument("--minutes",type=int,default=0,help="按真实分钟采样，0 仅核对最终计数")
    args=parser.parse_args()
    if not (0<=args.minutes<=1440 and 1<=args.rounds<=500 and 1<=args.tasks<=250 and 1<=args.steps<=30):
        parser.error("分钟 0–1440，轮次 1–500，每窗工单 1–250，步骤 1–30")
    print(json.dumps(measure(args.rounds,args.tasks,args.steps,args.minutes)))
