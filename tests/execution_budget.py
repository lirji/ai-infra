"""只在隔离实例竞争三级额度，验证失败原子性、未决查账和超额冻结。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
from uuid import uuid4

from private_database import temporary_database
from rollup import Database


with temporary_database() as private:
    db=Database(private)
    sql=db.sql
    sql("""create table project(id integer primary key,tenant text);
        insert into project values(1,'alpha');
        create table event_outbox(project int,topic text,reference text);""")
    for name in ("V58__task_value","V60__task_timeline","V66__task_block","V67__execution_budget"):
        sql(Path("control/src/main/resources/db/migration/"+name+".sql").read_text())
    task,trial,operation,receipt=[str(uuid4()) for _ in range(4)]
    sql(f"""insert into task_identity values('{task}',1,'alpha','app','t','v1',100);
        insert into execution_budget(project,tenant_ref,kind,ref,cap,expires_at) values
        (1,'alpha','PROJECT','00000000-0000-0000-0000-000000000000',100,now()+interval '1 hour'),
        (1,'alpha','TASK','{task}',80,now()+interval '1 hour'),
        (1,'alpha','TRIAL','{trial}',60,now()+interval '1 hour');""")

    def attempt(query):
        result=subprocess.run(db.cmd,input=query,text=True,env=db.env,capture_output=True,timeout=10)
        if result.returncode:
            for reason in ("EXECUTION_SCOPE","EXECUTION_CONFLICT","EXECUTION_LIMIT","RECEIPT_CONFLICT"):
                if reason in result.stderr:
                    return reason
            raise AssertionError(result.stderr)
        return result.stdout.strip()

    def reserve(op=operation,seq=1,cap=60):
        return attempt(f"select reserve_execution(1,'alpha','{task}','{trial}','{op}',{seq},repeat('a',64),{cap})")

    def settle(seq=1,cost=20,key=receipt):
        return attempt(f"select settle_execution(1,'alpha','{operation}',{seq},'{key}',{cost})")

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(reserve,[operation,operation]))==["CHECK_REQUIRED","RESERVED"]
    assert reserve(seq=2)=="EXECUTION_CONFLICT"
    assert reserve(cap=59)=="EXECUTION_CONFLICT"
    assert reserve(str(uuid4()),cap=1)=="EXECUTION_LIMIT"
    assert sql("select sum(pending) from execution_budget")=="180"
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(settle,[1,1]))==["SETTLED","SETTLED"]
    assert settle(cost=25)=="RECEIPT_CONFLICT"
    assert sql("select sum(pending),sum(spent) from execution_budget")=="0|60"
    rival=str(uuid4())
    with ThreadPoolExecutor(2) as pool:
        outcomes=list(pool.map(lambda op:reserve(op,2 if op==operation else 1,40),[operation,rival]))
    assert sorted(outcomes)==["EXECUTION_LIMIT","RESERVED"]
    winner,seq=(operation,2) if outcomes[0]=="RESERVED" else (rival,1)
    assert sql("select sum(pending) from execution_budget")=="120"
    assert sql(f"select settle_execution(1,'alpha','{winner}',{seq},gen_random_uuid(),41)")=="OVERRUN"
    assert sql("select sum(pending),sum(spent),bool_and(stopped) from execution_budget")=="0|183|t"
    assert reserve(str(uuid4()),cap=1)=="EXECUTION_LIMIT"
    sql("select block_task(1,'alpha','app','t',gen_random_uuid(),1)")
    assert reserve(str(uuid4()),cap=1)=="EXECUTION_SCOPE"
    assert sql("select count(*) from event_outbox")=="4"
print("PASS three-level reservation, replay, last capacity race, overrun and stop")
