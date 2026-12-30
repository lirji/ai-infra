"""将真实复算函数的受控输出登记到隔离 PostgreSQL，逐版复核并冻结。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from private_database import temporary_database
from rollup import Database
from task_purge import attempt
from task_portfolio_cases import entry,freeze,USD,reconcile,canonical,digest


def verify(db):
    sql=db.sql
    sql("""create table project(id integer primary key,tenant text); insert into project values(1,'alpha');
        create table event_outbox(project int,topic text,reference text);""")
    for v in (58,91):
        file,=Path("control/src/main/resources/db/migration").glob(f"V{v}__*.sql")
        sql(file.read_text())
    sql("""create role prepare login;create role review login;
        grant execute on function prepare_task_charge(integer,text,text,text,text,text,text,jsonb) to prepare;
        grant execute on function freeze_task_charge(integer,text,text,text,text,text,numeric) to prepare,review;
        insert into task_value_snapshot values(1,'alpha','desk',0,3,3,1,repeat('a',64),repeat('b',64),'{"decision":"REVIEW"}')""")
    a,b=entry("r",1200),entry("r",300,2)
    c=dict(entry("r",-200,3),reverses=2,approval="credit")
    batches,plan=freeze([[a],[a,b],[c,c]])
    report=reconcile(batches,plan,1,100,dict(r=13*USD))
    assert report["decision"]=="REVIEW"
    def prepare(i):
        row=report["revisions"][i]
        prior="'"+batches[i]["previous"]+"'" if i else "null"
        return f"""set session authorization prepare;
            select prepare_task_charge(1,'alpha','desk',repeat('a',64),'{digest(plan)}',{prior},'adjust','{canonical(row)}')"""
    attempt(db,prepare(1),"CHARGE_SEQUENCE")
    attempt(db,prepare(0).replace("desk","other"),"CHARGE_SCOPE")
    for i,row in enumerate(report["revisions"]):
        assert sql(prepare(i))==sql(prepare(i))=="REVIEW"
        attempt(db,prepare(i).replace("adjust","other"),"CHARGE_CONFLICT")
        if i<2:
            attempt(db,prepare(i+1),"CHARGE_SEQUENCE")
        q=f"""set session authorization review;
              select freeze_task_charge(1,'alpha','desk','{row["receipt"]}','{digest(plan)}','{row["digest"]}',{row["knownNano"]})"""
        assert sql(q.replace("authorization review","authorization prepare"))=="f"
        assert sql(q.replace(digest(plan),"wrong"))=="f"
        with ThreadPoolExecutor(2) as pool:
            assert list(pool.map(sql,[q,q]))==["t","t"]
        assert sql(prepare(i))=="FROZEN"
    assert sql("select count(*) from event_outbox")=="3"
    assert sql("select net_nano,delta_nano from task_charge_basis order by revision").splitlines()==[
        f"{n*USD}|{d*USD}" for n,d in ((12,12),(15,3),(13,-2))]
    attempt(db,"set session authorization prepare;delete from task_charge_basis","permission denied")
    print("PASS paired financial approval, immutable 12/15/13, +3/-2, competing freezes and replay")


if __name__=="__main__":
    with temporary_database() as private:
        verify(Database(private))
