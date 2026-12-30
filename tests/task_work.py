"""隔离库中并发争用导入槽，验证调度轮次、失租隔离和终态。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from private_database import temporary_database
from rollup import Database
from task_purge import attempt


def verify(db):
    sql=db.sql
    sql("create table project(id int primary key,tenant text); insert into project values(1,'a'),(2,'a'),(3,'b'),(4,'c')")
    for v in (58,59,60,61,66,68,69,81):
        path,=Path("control/src/main/resources/db/migration").glob(f"V{v}__*.sql")
        sql(path.read_text())
    streams={i:str(uuid4()) for i in range(1,5)}
    for i,s in streams.items():
        sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,
          active,page_required,scheduled) select '{s}',id,tenant,'app','ops','v',true,true,true from project where id={i}""")
    until=sql("select now()+interval '1 hour'")
    def enqueue(i,n,op="STAGE"):
        job=str(uuid4())
        query=f"select enqueue_task_work('{job}','{streams[i]}',repeat('a',64),'{op}',{n},'{until}')"
        return job,query
    def claim(k="IMPORT"):
        return sql(f"select * from claim_task_work('{k}')")
    def finish(i,n,lease):
        return f"select check_task_work('{streams[i]}',repeat('a',64),'STAGE',{n},'{lease}',true)"
    sql("update task_work_pool set backlog=5,tenant_backlog=3 where kind='IMPORT'")
    jobs=[]
    for i,n in [(1,1),(1,2),(2,1),(3,1),(4,1)]:
        job,q=enqueue(i,n)
        assert sql(q)==sql(q)=="WAITING"
        jobs.append(job)
        if len(jobs)==3:
            assert sql(enqueue(1,3)[1])=="REJECTED"
    attempt(db,q.replace("'STAGE',1","'STAGE',2"),"TASK_WORK_CONFLICT")
    assert sql(enqueue(4,2)[1])=="REJECTED"
    with ThreadPoolExecutor(6) as pool:
        results=list(pool.map(lambda _:claim(),range(6)))
    active=dict(r.split('|') for r in results if r)
    assert results.count("")==4 and set(active)=={jobs[0],jobs[3]},results
    assert sql(enqueue(1,0,"REBUILD")[1])=="WAITING" and claim("REPAIR")
    assert not claim("REPAIR")
    token=active[jobs[0]]
    assert sql(finish(1,2,token))=="f"
    sql("update task_work_pool set paused=true where kind='IMPORT'")
    assert sql(finish(1,1,token))=="f" and not claim()
    sql("update task_work_pool set paused=false")
    assert sql(finish(1,1,token))=="t"
    assert claim().split('|')[0]==jobs[4]
    assert sql(finish(3,1,active[jobs[3]]))=="t"
    job,token=claim().split('|')
    assert job==jobs[2]
    sql(f"update task_work set expires=now() where job='{job}'")
    assert sql(finish(2,1,token))=="f"
    assert claim().split('|')[0]==jobs[1]
    assert sql(f"select cancel_task_work('{jobs[1]}')")=="CANCELED"
    assert sql(f"select cancel_task_work('{jobs[0]}')")=="DONE"
    for _ in range(2):
        again,new=claim().split('|')
        assert again==job and new!=token and sql(finish(2,1,token))=="f"
        sql(f"update task_work set expires=now() where job='{job}'")
    assert not claim() and sql(f"select state from task_work where job='{job}'")=="EXPIRED"
    assert sql("select count(*) from task_work where state='DONE'")=="2"
    print("PASS bounded pools, six claimants, tenant and project rotation, pause, stale attempt and retry limit")


if __name__=="__main__":
    with temporary_database() as private:
        verify(Database(private))
