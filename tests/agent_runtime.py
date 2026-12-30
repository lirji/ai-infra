"""三轮重置工作流库，读写回执、意图、失租、改参和崩溃均经 PostgreSQL 事务验证。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from private_database import temporary_database
from rollup import Database
from task_purge import attempt


def verify(db):
    sql=db.sql
    sql(Path("sdk/application/agent.sql").read_text())
    run,task,read,write,owner,ticket,other=[str(uuid4()) for _ in range(7)]
    sql(f"""create table mock_order(id int primary key,changes int); insert into mock_order values(1,0);
      insert into run_checkpoint(tenant,run_id,task_id,subject_ref,plan_digest,plan_revision,authority,deadline,cap)
        values('t','{run}','{task}','owner',repeat('c',64),1,1,now()+interval '1 hour',12);
      insert into tool_operation(tenant,run_id,operation_id,step,requires,tool,tool_version,effect,binding,authority,ceiling)
        values('t','{run}','{read}',1,'{{}}','query','v1','READ',repeat('a',64),1,5),
          ('t','{run}','{write}',2,'{{1}}','order','v1','WRITE',repeat('b',64),1,7);
      insert into intent_reservation values('t','order','refund',1,'{write}')""")
    claim=f"select claim_run('t','{run}','{owner}',repeat('c',64))"
    attempt(db,claim,"RUN_UNAVAILABLE")
    seal=f"select seal_run('t','{run}',repeat('c',64))"
    sql("update run_checkpoint set cap=11")
    attempt(db,seal,"PLAN_INVALID")
    sql("update run_checkpoint set cap=12")
    assert len(sql(seal))==64
    assert sql(claim)=="1"
    attempt(db,claim.replace(owner,other),"RUN_UNAVAILABLE")
    confirm=f"select confirm_write('t','{run}','{write}','owner',repeat('b',64),'{ticket}',now()+interval '20 minutes')"
    assert sql(confirm.replace("'owner'","'other'"))=="f" and sql(confirm)=="t"
    prefix=f"'t','{run}',"
    def operation(op,h,token):
        return f"select dispatch_step({prefix}'{op}','{owner}',1,repeat('{h}',64),{token})"
    first=operation(read,"a","null")
    second=operation(write,"b",f"'{ticket}'")
    assert sql(second)=="f"
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(sql,[first,first]))==["f","t"]
    assert sql(first.replace("dispatch","admit"))=="t"
    lookup=lambda op:f"select lookup_step({prefix}'{op}')"
    sql(f"insert into tool_receipt values('t','{read}',repeat('a',64),1,gen_random_uuid(),'SUCCEEDED',0,3)")
    assert sql(lookup(read))=="SUCCEEDED"
    assert sql(second.replace(ticket,other))=="f"
    assert sql(second.replace("'b'","'x'"))=="f"
    sql("update run_checkpoint set cap=9")
    assert sql(second)=="f"
    sql("update run_checkpoint set cap=12")
    sql("update tool_operation set tool_version='v2' where step=2")
    assert sql(second)=="f"
    sql("update tool_operation set tool_version='v1' where step=2")
    assert sql(second)=="t" and sql(second)=="f"
    admit=second.replace("dispatch","admit")
    sql("update run_checkpoint set enabled=false")
    assert sql(admit)=="f"
    sql("update run_checkpoint set enabled=true")
    assert sql(admit.replace(ticket,other))=="f" and sql(admit.replace("'b'","'x'"))=="f"
    # 同一事务中检查准入并登记回执，模拟响应丢失。先模拟崩溃回滚，再提交一次。
    domain=f"""do $$ begin
        if not ({admit}) then raise exception 'DOMAIN_DENIED'; end if;
        update mock_order set changes=changes+1;
        insert into tool_receipt values('t','{write}',repeat('b',64),2,gen_random_uuid(),'SUCCEEDED',1,6);
        end $$;"""
    sql("begin;"+domain+"rollback;")
    assert sql("select changes from mock_order")=="0"
    sql(domain)
    attempt(db,domain,"DOMAIN_DENIED")
    sql("update run_checkpoint set lease_until=now()")
    assert sql(claim.replace(owner,other))=="2"
    assert sql(admit)=="f" and sql(second)=="f"
    assert sql("select action from operation_followup")=="LOOKUP_ONLY"
    sql("update run_checkpoint set enabled=false")
    replan=f"""insert into run_checkpoint(tenant,run_id,task_id,subject_ref,plan_digest,plan_revision,authority,deadline,cap)
      values('t','{other}','{task}','owner',repeat('d',64),2,1,now()+interval '10 minutes',1)"""
    attempt(db,replan,"REPLAN_BLOCKED")
    assert sql("select reserved,spent from run_checkpoint")=="7|3"
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(sql,[lookup(write)]*2))==["SUCCEEDED"]*2
    assert sql("select changes from mock_order")=="1"
    assert sql("select reserved,spent from run_checkpoint")=="0|9"
    sql(replan)
    attempt(db,f"""insert into tool_operation(tenant,run_id,operation_id,step,tool,tool_version,effect,binding,authority,ceiling)
        values('t','{other}','{other}',1,'order','v1','WRITE',repeat('e',64),1,1);
        insert into intent_reservation values('t','order','refund',1,'{other}')""","duplicate key")


def parallel(db):
    """三条独立读争用两个槽，封口阻断总额超支、重复意图，接管后原代不得准入。"""
    sql=db.sql
    run,worker,new=[str(uuid4()) for _ in range(3)]
    ids=[str(uuid4()) for _ in range(3)]
    sql(f"""insert into run_checkpoint(tenant,run_id,task_id,subject_ref,plan_digest,plan_revision,authority,deadline,cap)
        values('p','{run}',gen_random_uuid(),'owner',repeat('a',64),1,1,now()+interval '5 minutes',11)""")
    for step,op in enumerate(ids,1):
        sql(f"""insert into tool_operation(tenant,run_id,operation_id,step,tool,tool_version,effect,binding,authority,ceiling)
            values('p','{run}','{op}',{step},'query','1','READ',repeat('{step}',64),1,4)""")
    seal=f"select seal_run('p','{run}',repeat('a',64))"
    attempt(db,seal,"PLAN_INVALID")
    sql("update run_checkpoint set cap=12 where tenant='p';update tool_operation set binding=repeat('1',64) where tenant='p'")
    attempt(db,seal,"PLAN_INVALID")
    sql("update tool_operation set binding=repeat(step::text,64) where tenant='p'")
    assert len(sql(seal))==64
    claim=f"select claim_run('p','{run}','{worker}',repeat('a',64))"
    assert sql(claim)=="1"
    queries=[f"select dispatch_step('p','{run}','{op}','{worker}',1,repeat('{i}',64),null)" for i,op in enumerate(ids,1)]
    with ThreadPoolExecutor(3) as pool:
        results=list(pool.map(sql,queries))
    assert sorted(results)==["f","t","t"]
    sql("update run_checkpoint set lease_until=now() where tenant='p'")
    assert sql(claim.replace(worker,new))=="2"
    for query in queries:
        assert sql(query)=="f" and sql(query.replace("dispatch_step","admit_step"))=="f"
        assert sql(query.replace(f"'{worker}',1",f"'{new}',2"))=="f"
    assert sql("select reserved,spent from run_checkpoint where tenant='p'")=="8|0"


if __name__=="__main__":
    for _ in range(3):
        with temporary_database() as private:
            verify(Database(private))
            parallel(Database(private))
    print("PASS three independent resets, fenced dispatch, rollback, lost reply, lookup and unique settlement")
