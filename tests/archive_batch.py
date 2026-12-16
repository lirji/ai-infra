"""用临时 PostgreSQL 验证按项目导出、确认和并发清理，不读取工作区连接。"""
import os,secrets,subprocess,sys,shutil
from concurrent.futures import ThreadPoolExecutor
import check,private_database,budget,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import ops_local as ops

def exercise(base,private):
    port,password=private
    sql=shutil.which("psql") or "/opt/homebrew/opt/libpq/bin/psql"
    def execute(query):
        return subprocess.check_output([sql,"-XAtq","-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p",str(port),"-U","nexus","postgres","-c",query],env={"PGPASSWORD":password},text=True).strip()
    execute("""insert into event_history(project,seq,topic,reference,created,delivered)
      select p,-n,'CHANGE','archive-test',now()-interval '92 days',now()-interval '91 days'
      from generate_series(1,501)n cross join generate_series(1,2)p""")
    check.admin=base+"/admin/v1/projects/"
    path="/suite/archive"
    def page(p):
        return check.manage(path+"?days=90",p=p,user="admin")
    sample=page(1)
    ids=[r["seq"] for r in sample["events"]]
    assert len(ids)==500
    body=dict(workspace=sample["workspace"],days=90,sequences=ids)
    check.manage(path+"/prune",dict(body,sequences=ids[:-1]),409,1,"admin")
    check.manage(path+"/prune",body,403,2,"team")
    def prune(_):
        try:return check.manage(path+"/prune",body,p=1,user="admin")["removed"]
        except AssertionError as err:
            if err.args[0][1]!=409:raise
            return 0
    with ThreadPoolExecutor(2) as pool:assert sorted(pool.map(prune,range(2)))==[0,500]
    assert len(page(1)["events"])==1 and len(page(2)["events"])==500
    assert execute("select count(*) from event_history where reference='archive-test'")== "502"
    api=ops.project_api(int(base.rsplit(":",1)[1]),1)
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        result=ops.archive(api,folder,90,None)
        assert result["events"]==1
        assert ops.archive(api,folder,90,result["sha256"])["removed"]==1
        assert not page(1)["events"]
    print("PASS 500 条上限、陈旧批次拒绝、跨项目隔离、并发只清一次")

if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):os.environ[name+"_PASSWORD"]=secrets.token_hex(22)
    os.environ.setdefault("NEXUS_TEST_PG_BIN",os.path.abspath(".local/private-pg/package/native/bin"))
    def start(fn,extra,private):
        def archive_check(base):fn(base,private)
        budget.run(archive_check,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2"},private=private)
    private_database.run=start
    private_database.isolated(exercise)
