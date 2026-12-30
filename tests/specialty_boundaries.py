"""隔离库测试运行包领取、投影切读和职责分离。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
import json
import sys
sys.path.insert(0,"scripts")
from private_database import temporary_database
from rollup import Database
from task_purge import attempt
from blind_review import seal
from v9_evaluation import digest


def blind(db):
    sql=db.sql
    sql(Path("runtime/blind_package.sql").read_text())
    sql("""create role keeper login;create role runner login;
        grant usage on schema blind_vault to keeper,runner;
        grant execute on all functions in schema blind_vault to keeper,runner;
        grant insert(run,seal,reader,lease,expires,questions) on blind_vault.package to keeper""")
    sample=dict(id="sample",questionRef="opaque",answerRef="hidden",split="BLIND",at=10,origin="REAL",links=["group"])
    sealed=seal([sample],dict(revision="v",blindAfter=10,maxFamily=1,retired=[]))
    run,lease=uuid4(),uuid4()
    pin=sealed["seal"]
    def register(rows):
        return f"""set session authorization keeper;insert into blind_vault.package(run,seal,reader,lease,expires,questions)
            values('{run}','{pin}','runner','{lease}',now()+interval '5 minutes','{json.dumps(rows)}')"""
    attempt(db,register([dict(sealed["run"][0],answerRef="hidden")]),"INVALID_PACKAGE")
    sql(register(sealed["run"]))
    claim=f"set session authorization runner;select blind_vault.claim('{run}','{lease}','{pin}')"
    assert not sql(claim.replace("runner","keeper"))
    assert not sql(claim.replace(pin,"wrong"))
    with ThreadPoolExecutor(2) as pool:
        a,b=pool.map(sql,[claim]*2)
    assert a and a==b
    read=f"set session authorization runner;select blind_vault.read_questions('{run}','{lease}','{a}')"
    assert json.loads(sql(read))==sealed["run"]
    assert not sql(read.replace(str(lease),str(uuid4())))
    attempt(db,"set session authorization runner;select * from blind_vault.package","permission denied")
    with ThreadPoolExecutor(1) as pool:
        with db.unfinished(f"set session authorization keeper;select blind_vault.invalidate('{run}')"):
            late=pool.submit(sql,read)
        assert not late.result()
    assert not sql(claim)
    print("PASS sealed package, simultaneous claims, wrong lease, role and withdrawal")


def projection(db):
    sql=db.sql
    sql(Path("runtime/projection_switch.sql").read_text())
    scope,pin=uuid4(),digest("build")
    sql(f"""create role store_a login;create role store_b login;create role approver login;
        grant usage on schema projection_guard to store_a,store_b,approver;
        grant execute on all functions in schema projection_guard to store_a,store_b,approver;
        insert into projection_guard.head values('{scope}',1,'A',1,'{pin}','{digest(1)}','store_a','store_b','approver')""")
    def change(cmd,b,g=1,target="B"):
        return f"""set session authorization approver;select projection_guard.switch_read(
            '{scope}',{g},'{target}','{pin}','{digest(b)}','{cmd}')"""
    def observe(batch,swap=False,g=1):
        cut=digest(batch)
        sql(f"update projection_guard.head set batch={batch},cut='{cut}'")
        for side in ("a","b"):
            totals=[20,10] if swap and side=="b" else [10,20]
            result=digest(dict(a=totals[0],b=totals[1],visible=["a"]))
            query=f"""set session authorization store_{side}; select projection_guard.observe(
                '{scope}',{g},{batch},'{pin}','{cut}','{result}','2099-01-01')"""
            assert sql(query)=="t"
            assert sql(query.replace("store_"+side,"approver"))=="f"
    observe(1)
    assert not sql(change(uuid4(),1))
    observe(2,True)
    assert not sql(change(uuid4(),2))
    observe(3)
    assert not sql(change(uuid4(),3))
    observe(4)
    calls=[change(uuid4(),4) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(sql,calls))
    assert sorted(results)==["","2"]
    assert sql(calls[results.index("2")])=="2"
    assert not sql(change(uuid4(),4,2,"A"))
    observe(5,g=2)
    observe(6,g=2)
    assert sql(change(uuid4(),6,2,"A"))=="3"
    assert sql("select active,generation from projection_guard.head")=="A|3"
    assert sql("select count(*) from projection_guard.change_log")=="2"
    print("PASS equal totals with swapped keys, consecutive seals, switch race, original receipt, rollback")


if __name__=="__main__":
    with temporary_database() as private:
        db=Database(private)
        blind(db)
        projection(db)
