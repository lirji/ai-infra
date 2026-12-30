"""在短期 PostgreSQL 用两个独立登录验证处置、重试和结案。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from uuid import uuid4

from private_database import temporary_database
from rollup import Database


def attempt(db,query,reason=None):
    result=subprocess.run(db.cmd,input=query,text=True,capture_output=True,env=db.env,timeout=15)
    if reason:
        assert result.returncode and reason in result.stderr,result.stderr
    else:
        assert result.returncode==0,result.stderr
    return result.stdout.strip()


def verify(private):
    db=Database(private)
    sql=db.sql
    sql("create table project(id int primary key,tenant text); insert into project values(1,'alpha')")
    for version in (58,60,66,71):
        file,=Path("control/src/main/resources/db/migration").glob(f"V{version}__*.sql")
        sql(file.read_text())
    sql("""insert into task_identity(project,tenant_ref,app,task_ref,mapping_revision,opened_at)
           values(1,'alpha','desk','x','v1',1),(1,'alpha','desk','y','v1',1);
           insert into task_derivation values(1,'alpha','desk','x','VECTOR','vec',1,'search'),
             (1,'alpha','desk','x','ARCHIVE','cold',4,'ops');
           insert into task_purge_grant select 1,'alpha','desk','nexus',d,now()+interval '1 day'
             from unnest(array['SEAL','RECORD','VERIFY']) d;""")
    # 使用临时库自身生成的口令，仅在该短期实例登记测试身份。
    sql(f"create role independent login password '{private[1]}'")
    sql("grant execute on function task_purge_command(integer,text,text,uuid,jsonb) to independent")
    reviewer=Database(private)
    reviewer.cmd[reviewer.cmd.index("nexus")]="independent"
    request=str(uuid4())
    block=f"select block_task(1,'alpha','desk','x','{request}',3)"
    assert sql(block)==request
    assert sql("select task_ref from visible_task_identity")=="y"
    attempt(db,"insert into task_derivation values(1,'alpha','desk','x','CACHE','c',1,'ops')","DERIVATION_BLOCKED")
    def command(data,reason=None,actor=db):
        payload=json.dumps(data).replace("'","''")
        return attempt(actor,f"select task_purge_command(1,'alpha','desk','{request}','{payload}')",reason)
    vector=dict(store="VECTOR",objectRef="vec",revision=1,ownerRef="search")
    cold=dict(store="ARCHIVE",objectRef="cold",revision=4,ownerRef="ops")
    inventory=dict(action="SEAL",evidenceRef="manifest",targets=[vector,cold])
    command(dict(inventory,targets=[vector]),"PURGE_INVENTORY")
    command(dict(inventory,tenant="beta"),"PURGE_FORMAT")
    command(dict(inventory,targets=[vector,vector]),"PURGE_INVENTORY")
    assert command(inventory)=="PURGING"
    assert command(dict(inventory,targets=[cold,vector]))=="PURGING"
    verify=dict(action="VERIFY",evidenceRef="audit")
    command(verify,"PURGE_DENIED",reviewer)
    sql("insert into task_purge_grant values(1,'alpha','desk','independent','VERIFY',now()+interval '1 day')")
    command(verify,"PURGE_INDEPENDENCE",reviewer)
    receipt=dict(action="PURGED",store="VECTOR",objectRef="vec",revision=1,receiptId=str(uuid4()),evidenceRef="v")
    command(dict(receipt,revision=2),"PURGE_TARGET")
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(command,[receipt,receipt]))==["PURGING","PURGING"]
    command(dict(receipt,evidenceRef="changed"),"PURGE_TARGET")
    hold=dict(receipt,store="ARCHIVE",objectRef="cold",revision=4,receiptId=str(uuid4()),evidenceRef="retained",
              action="RESTRICTED_PENDING_EXPIRY",recheckAt="2099-01-01T00:00:00Z")
    command(dict(hold,recheckAt="2001-01-01T00:00:00Z"),"PURGE_TARGET")
    assert command(hold)=="PURGING"
    assert sql("""begin; update task_purge_receipt set recheck_at=now()-interval '1 day'
           where recheck_at is not null; select state,overdue from task_purge_status; rollback""")=="PURGING|1"
    assert sql("select state,targets,purged from task_purge_status")=="PURGING|2|1"
    command(verify,"PURGE_INDEPENDENCE",reviewer)
    assert command(dict(hold,action="PURGED",recheckAt=None,receiptId=str(uuid4()),evidenceRef="removed"))=="VERIFYING"
    command(verify,"PURGE_INDEPENDENCE")
    assert command(verify,actor=reviewer)=="CLOSED"
    assert command(verify,actor=reviewer)=="CLOSED"
    assert command(hold)=="CLOSED"
    assert sql("select count(*) from task_purge_receipt")=="3"
    assert sql("select task_ref from visible_task_identity")=="y"
    sql("update task_purge_grant set valid_until=now()")
    command(verify,"PURGE_DENIED",reviewer)
    print("PASS inventory equality, concurrent receipts, retention, independent review and revocation")


if __name__=="__main__":
    with temporary_database() as private:
        verify(private)
