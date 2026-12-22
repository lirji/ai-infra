"""只连接本进程临时库，验证汇总领取、热点分散、并发回源及事务回滚。"""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import subprocess
from private_database import temporary_database
from budget import run


class Database:
    def __init__(self,private):
        port,password=private
        self.cmd=[shutil.which("psql") or "/opt/homebrew/opt/libpq/bin/psql","-XqAt",
                  "-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p",str(port),"-U","nexus","postgres"]
        self.env={"PGPASSWORD":password,"PGOPTIONS":"-c lock_timeout=1500 -c timezone=UTC"}

    def sql(self,query):
        return subprocess.check_output(self.cmd,input=query,text=True,env=self.env,timeout=90).strip()

    @contextmanager
    def unfinished(self,query,commit=True):
        with subprocess.Popen(self.cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=self.env) as conn:
            try:
                conn.stdin.write("begin; "+query+";select 'ready';\n")
                conn.stdin.flush()
                result=[]
                while True:
                    line=conn.stdout.readline()
                    if not line:raise AssertionError("独立事务提前结束")
                    if line.strip()=="ready":break
                    result.append(line.strip())
                yield result
                if commit:
                    conn.stdin.write("commit;\n")
            finally:
                conn.stdin.close()
                conn.wait(timeout=5)
                assert conn.returncode==0


def setup(private):
    # 使用真实 Flyway 和控制面构建测试库。退出后没有定时刷新干扰可重复的争用时序。
    for name in ("ADMIN","DB","TEAM"):
        os.environ[name+"_PASSWORD"]=secrets.token_hex(22)
    run(lambda base: None,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"},private=private)
    db=Database(private)
    db.sql("""insert into api_key(id,project,digest,label,expires)
           values('00000000-0000-0000-0000-000000000001',1,repeat('e',64),'sample',now()+interval '1 day')""")
    return db


def usage(n,day="2025-10-03"):
    return f"""insert into usage_record(id,project,key_id,revision,outcome,created)
        values('{n:032x}',1,'00000000-0000-0000-0000-000000000001',1,'FAILED','{day}T12:00Z')"""


def verify_usage(db):
    sql=db.sql
    dirty="select count(*) from usage_dirty"
    totals="select sum((coalesce(measures,measure_usage(project,billed))).requests) from usage_day where project=1"
    from capacity import statements
    pending=statements("Store","backlog")
    sql(usage(1))
    sql("update usage_dirty set queued_at=now()-interval '90 seconds'")
    sql("update usage_record set outcome=outcome")
    rows={k:(int(n),int(age)) for k,n,age in (line.split("|") for line in sql(pending).splitlines())}
    assert rows["usage"][0]==1 and rows["usage"][1]>=90 and rows["ledger"][0]>=1,rows
    with db.unfinished(usage(17)):
        sql(usage(2))
        assert sql(dirty)=="2"
        assert sql("select refresh_usage_days()")=="1"
        assert sql(dirty)=="1" and sql(totals)=="2"
    assert sql(totals)=="3"
    with db.unfinished("select refresh_usage_days()",commit=False) as result:
        assert result==["1"],result
        assert sql("select refresh_usage_days()")=="0"
        sql(usage(3))
    assert sql(totals)=="4"
    assert sql("select refresh_usage_days()")=="1"
    assert sql(dirty)=="0" and sql(totals)=="4"
    sql(usage(4,"2025-10-04"))
    with db.unfinished("select refresh_usage_days()") as result:
        assert result==["1"]
        sql(usage(5,"2025-10-04"))
    assert sql(dirty)=="1" and sql(totals)=="6"
    sql("update usage_record set created=null where id='00000000-0000-0000-0000-000000000005'")
    assert sql(totals)=="6"
    assert sql("select refresh_usage_days()")=="2"
    assert sql("select count(*) from usage_drift")=="0"
    sql("delete from usage_record")
    assert sql(totals)=="0"
    assert sql("select refresh_usage_days()")=="3"
    assert sql(dirty)=="0"
    assert "usage|" not in sql(pending)
    print("PASS independent write buckets, skip locked, rollback, null dates and live fallback")


def verify_refresh(db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from unittest.mock import patch
    from capacity import PENDING, refresh

    refresh(db)
    for number,commit in ((21,True),(22,False)):
        db.sql(usage(number))
        waiting=Event()
        sql=db.sql
        def observe(query):
            result=sql(query)
            if query==PENDING and result=="1|1":waiting.set()
            return result

        with ThreadPoolExecutor(1) as pool, patch.object(db,"sql",observe):
            with db.unfinished("select refresh_usage_days(),refresh_ledger_days()",commit) as rows:
                assert rows==["1|1"],rows
                task=pool.submit(refresh,db)
                assert waiting.wait(3) and not task.done()
            task.result(timeout=6)
        assert sql(PENDING)=="0|0"
    db.sql(usage(23))
    with db.unfinished("select refresh_usage_days(),refresh_ledger_days()",commit=False):
        try:refresh(db,idle_timeout=.1)
        except TimeoutError as error:assert "1|1" in str(error)
        else:raise AssertionError("持锁时错误报告汇总完成")
    refresh(db)
    assert db.sql("select count(*) from usage_drift")=="0"
    print("PASS final rollup batch commit, rollback, bounded wait and recovery")


def verify_idle(db):
    query=Path("scripts/release-idle.sql").read_text()
    assert db.sql(query)=="1"  # setup 的有效密钥
    db.sql("update api_key set revoked=true")
    assert db.sql(query)=="0"
    for command in (
        "insert into quality_job(project,cases) values(1,'[]')",
        "update quality_job set state='running'",
        "update quality_job set state='passed'; insert into batch_cipher(id,payload,waiting) values(repeat('a',64),'',1)",
        "update batch_cipher set waiting=0,worker='test'",
    ):
        db.sql(command)
        assert db.sql(query)=="1"
    db.sql("update batch_cipher set worker=null")
    assert db.sql(query)=="0"
    print("PASS release guard for keys, queued/running evaluations, waiting/leased batches and idle")


if __name__=="__main__":
    os.environ.setdefault("NEXUS_TEST_PG_BIN",str(Path(".local/private-pg/package/native/bin").resolve()))
    with temporary_database() as private:
        db=setup(private)
        verify_usage(db)
        verify_refresh(db)
        verify_idle(db)
