"""短期控制面与真实隔离执行器。仅装载签入的开发样例，终态不返回原文或路径。"""
import base64
import os
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import budget,check
from command_replay import send,events
from private_database import temporary_database
from rollup import Database
from task_purge import attempt
from agent_skills import sample
from skills.__main__ import dump
from skills.bound import fingerprint,versions
from skill_job import run


def verify(db,root):
    sql=db.sql
    sql("""create role validator;create role approver;
        grant select,update(state) on skill_version to validator,approver;
        insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision)
           values(2,'beta','team','desk','TASK_READ',now()+interval '1 hour',1);
        insert into task_identity(project,tenant_ref,app,task_ref,mapping_revision,opened_at)
           values(2,'beta','desk','sample','m1',1)""")
    task=sql("select id from task_identity where task_ref='sample'")
    path=f"/skills?app=desk&taskId={task}"
    def catalog():
        return check.manage(path)
    def post(data,key,status=202,lost=False):
        token=base64.b64encode(("team:"+os.environ["TEAM_PASSWORD"]).encode()).decode()
        return send(check.admin+"2/skill-runs",data,{"X-Nexus":"console","Authorization":"Basic "+token,
                          "Idempotency-Key":key},status,lost)
    for code,v in versions().items():
        sql(f"insert into skill_version(code,revision,artifact,schema_digest) values('{code}',1,'{v['artifact']}','{v['schema']}')")
        raw=dump(sample(code)).encode()
        ref=str(uuid4())
        (root/ref).write_bytes(raw)
        bind=f"""insert into skill_binding select gen_random_uuid(),2,'{task}',g.subject_ref,'review','desk',
            '{code}',1,'{ref}','{fingerprint(raw)}',g.revision,g.created_at,e.generation,true,g.valid_until
            from feature_grant g cross join execution_switch e where g.app='desk' and g.action='TASK_READ' and e.channel='ANALYSIS'"""
        if code==next(iter(versions())):
            attempt(db,bind,"SKILL_GRANT_REQUIRED")
            sql("""insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision)
                   values(2,'beta','team','other','SKILL_RUN',now()+interval '1 hour',1)""")
            attempt(db,bind,"SKILL_GRANT_REQUIRED")
            sql("update feature_grant set app='desk' where action='SKILL_RUN' and subject_ref='team' and project=2")
        sql(bind)
    assert catalog()==[]
    attempt(db,"update skill_version set state='APPROVED'","SKILL_TRANSITION")
    sql("set session authorization validator;update skill_version set state='VERIFIED'")
    attempt(db,"set session authorization validator;update skill_version set state='APPROVED'","SKILL_TRANSITION")
    sql("set session authorization approver;update skill_version set state='APPROVED'")
    items=catalog()
    assert len(items)==11 and check.manage(path,user="admin")==[]
    for i,item in enumerate(items):
        key=str(uuid4())
        body=dict(app="desk",taskId=task,**{k:item[k] for k in ("code","revision","purpose","binding")})
        post(body,key,lost=True)
        job=post(body,key)["runId"]
        assert post(body,key)["runId"]==job
        post(dict(body,purpose="other"),key,409)
        assert events(sql,2,"SKILL_RUN",job)==1
        url="/skill-runs/"+job
        assert check.manage(url)["status"]=="QUEUED"
        check.manage(url,status=404,user="admin")
        if i==0:
            proc=subprocess.run([os.sys.executable,"-B","scripts/skill_job.py",job],env=dict(os.environ,
                SKILL_EXPORT_ROOT=str(root)),text=True,capture_output=True,timeout=20)
            assert proc.returncode in (0,1),(proc.stdout,proc.stderr)
        else:
            assert run(job,root,sql) in ("PASS","REVIEW")
        row=check.manage(url)
        assert row["status"] in ("PASS","REVIEW") and "inputRef" not in row and len(row["resultDigest"])==64
        assert sql(f"select skill_ticket('{job}',gen_random_uuid(),true)")==""
    # 输入替换不应变成成功，旧租约和越权票不能回写。
    changed=post(body,str(uuid4()))["runId"]
    (root/sql(f"select input_ref from skill_binding where id='{body['binding']}'")).write_bytes(b"{}")
    assert run(changed,root,sql)=="FAILED"
    assert check.manage("/skill-runs/"+changed)["status"]=="FAILED"
    job2=post(body,str(uuid4()))["runId"]
    lease=str(uuid4())
    assert sql(f"select skill_ticket('{job2}','{lease}',true)")
    sql(f"update skill_run set lease_until=now() where id='{job2}'")
    expired=lease
    lease=str(uuid4())
    assert sql(f"select skill_ticket('{job2}','{lease}',true)")
    assert sql(f"select finish_skill('{job2}','{expired}','PASS',0,false,repeat('a',64))")=="f"
    # 只撤执行权，保留工单读取。结果、旧票、未派发任务均须立刻失效。
    waiting=post(body,str(uuid4()))["runId"]
    sql("""create temporary table saved as select * from feature_grant where project=2 and subject_ref='team'
            and app='desk' and action='SKILL_RUN';
            delete from feature_grant where skill_stamp in (select skill_stamp from saved);
            insert into feature_grant select * from saved""")
    assert not catalog()
    check.manage(url,status=404)
    post(body,str(uuid4()),409)
    assert not sql(f"select skill_ticket('{waiting}',gen_random_uuid(),true)")
    assert not sql(f"select skill_ticket('{job2}','{lease}',false)")
    assert sql(f"select finish_skill('{job2}','{lease}','PASS',0,false,repeat('a',64))")=="f"
    sql(bind)
    fresh,=catalog()
    assert fresh["binding"]!=body["binding"]
    rebound=dict(body,binding=fresh["binding"],code=fresh["code"])
    job2=post(rebound,str(uuid4()))["runId"]
    lease=str(uuid4())
    assert sql(f"select skill_ticket('{job2}','{lease}',true)")
    sql("update execution_switch set enabled=false,generation=generation+1 where channel='ANALYSIS'")
    assert not catalog() and not sql(f"select skill_ticket('{job2}','{lease}',false)")
    assert sql(f"select finish_skill('{job2}','{lease}','PASS',0,false,repeat('a',64))")=="f"
    sql("update execution_switch set enabled=true,generation=generation+1 where channel='ANALYSIS'")
    check.manage(url,status=404)
    assert not catalog()
    sql("select publish_task_queues(2,'beta','desk',1,gen_random_uuid(),'[]','[]')")
    attempt(db,bind,"SKILL_GRANT_REQUIRED")
    sql("""select sync_task_membership(2,'beta','team',1,'person','member','desk',true,now()+interval '1 hour',gen_random_uuid());
           update feature_grant set org_revision=1 where project=2 and app='desk' and subject_ref='team'""")
    sql(f"""select publish_task_queues(2,'beta','desk',2,gen_random_uuid(),
           jsonb_build_array(jsonb_build_object('task','{task}','queue','work')),
           jsonb_build_array(jsonb_build_object('actor','team','revision',1,'queue','work')))""")
    sql(bind)
    assert len(catalog())==1
    sql("select publish_task_queues(2,'beta','desk',3,gen_random_uuid(),'[]','[]')")
    assert not catalog()
    sql("update skill_version set state='DISABLED'")
    attempt(db,"update skill_version set state='APPROVED'","SKILL_TRANSITION")
    print("PASS 11 pinned skill jobs, independent lifecycle, private worker, idempotency, owner scope and revocation")


if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):
        os.environ[name+"_PASSWORD"]=secrets.token_hex(22)
    with TemporaryDirectory() as tmp,temporary_database() as private:
        os.environ.update(TASK_DB_PORT=str(private[0]),TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=private[1])
        def launch(base):
            check.admin=base+"/admin/v1/projects/"
            verify(Database(private),Path(tmp))
        budget.run(launch,private=private,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"})
