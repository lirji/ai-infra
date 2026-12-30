"""同库串行化试验，覆盖旧主写入、排空等待、切换回滚、回迁重投。"""
from pathlib import Path
from uuid import uuid4
from private_database import temporary_database
from rollup import Database
from task_purge import attempt


def verify(db):
    sql=db.sql
    sql(Path("runtime/site_authority.sql").read_text())
    sql("""create role east login; create role west login; create role coordinator login; create role keeper login;
        create role observer login;
        grant usage on schema site_guard to coordinator,keeper,observer;
        grant insert(evidence,quorum,forward_ok,reverse_ok,old_writer_blocked,probe) on site_guard.isolation_witness to observer;
        grant execute on function site_guard.advance(uuid) to coordinator;
        grant insert(evidence,partition_ref,epoch,phase,target,valid_until) on site_guard.clearance to keeper;
        insert into site_guard.authority values('p','east',1,'ACTIVE',null)""")
    tables="api_effect job_effect workflow_effect billing_effect budget_effect domain_effect".split()
    for table in tables:
        sql(f"""create table {table}(partition_ref text not null,id int primary key);
            grant insert,update,delete,select on {table} to east,west;
            create trigger guard before insert or update or delete on {table}
            for each row execute function site_guard.fence()""")
    def write(site,epoch,table="billing_effect",op=1):
        return f"set session authorization {site}; set nexus.writer_epoch='{epoch}'; insert into {table} values('p',{op})"
    def permit(epoch,stage,target,probe="ok"):
        receipt=uuid4()
        sql(f"""set session authorization keeper; insert into site_guard.clearance(evidence,partition_ref,epoch,phase,target,valid_until)
            values('{receipt}','p',{epoch},'{stage}','{target}',now()+interval '2 minutes')""")
        if stage!="DRAIN" and probe!="missing":
            blocked=["api","job","workflow","billing","budget","domain"]
            if probe=="partial":
                blocked.pop()
            sql(f"""set session authorization observer;
                    insert into site_guard.isolation_witness(evidence,quorum,forward_ok,reverse_ok,old_writer_blocked,probe)
                    values('{receipt}',{probe!="split"},{probe!="forward"},{probe!="reverse"},array{blocked},'{uuid4()}')""")
            if probe=="future":
                sql(f"update site_guard.isolation_witness set observed_at=now()+interval '1 minute' where evidence='{receipt}'")
            if probe=="expired":
                sql(f"update site_guard.isolation_witness set observed_at=now()-interval '1 minute' where evidence='{receipt}'")
        return f"set session authorization coordinator; select site_guard.advance('{receipt}')"
    for epoch,old,new in ((1,"east","west"),(2,"west","east")):
        early=permit(epoch,"FENCED",new)
        drain=permit(epoch,"DRAIN",new)
        with db.unfinished(write(old,epoch,op=epoch)):
            attempt(db,"set lock_timeout='100ms';"+drain,"lock timeout")
        assert sql(drain)==str(epoch)
        attempt(db,drain,"STALE_OR_UNAPPROVED")
        attempt(db,early,"ISOLATION_UNPROVEN")
        attempt(db,permit(epoch,"ACTIVE",new),"STALE_OR_UNAPPROVED")
        for stage in ("FENCED","RESTORED","VERIFIED","ACTIVE"):
            for site in (old,new):
                attempt(db,write(site,epoch,op=5),"WRITER_FENCED")
            if stage in ("FENCED","ACTIVE"):
                for probe in ("missing","forward","reverse","split","partial","expired","future"):
                    attempt(db,permit(epoch,stage,new,probe),"ISOLATION_UNPROVEN")
                    attempt(db,write(new,epoch+1,op=4),"WRITER_FENCED")
            step=permit(epoch,stage,new)
            if stage=="ACTIVE":
                with db.unfinished(step,commit=False):
                    pass
                attempt(db,write(new,epoch+1,op=5),"WRITER_FENCED")
            assert sql(step)==str(epoch+int(stage=="ACTIVE"))
        for table in tables:
            attempt(db,write(old,epoch,table),"WRITER_FENCED")
            attempt(db,write(new,epoch,table),"WRITER_FENCED")
        attempt(db,write(new,epoch+1,op=epoch),"duplicate key")
    attempt(db,write("east",1,op=3),"WRITER_FENCED")
    sql(write("east",3,op=3))
    assert sql("select count(*) from billing_effect")=="3"
    assert sql("select count(*) from site_guard.stage_receipt")=="10"


if __name__=="__main__":
    with temporary_database() as private:
        verify(Database(private))
    print("PASS single shared authority, six effect points, drain barrier, rollback and return")
