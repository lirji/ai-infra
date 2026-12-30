"""五路同时启动最多放入四副本，旧版占用必须等独立观察人释放。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from private_database import temporary_database
from rollup import Database


def verify(sql):
    sql(Path("runtime/pool_admission.sql").read_text())
    db,receipt=uuid4(),uuid4()
    sql(f"""create role deploy login; create role observer login;
        grant usage on schema pool_guard to deploy,observer;
        grant execute on all functions in schema pool_guard to deploy,observer;
        insert into pool_guard.plan values('{db}',1,100,20,array[32,14,12,6,8],'deploy','observer',now()+interval '5 minutes')""")
    ids=[uuid4() for _ in range(5)]
    def admit(i,rev=1):
        return f"set session authorization deploy;select pool_guard.admit('{db}',{rev},'{i}',array[8,3,3,1,2])"
    with ThreadPoolExecutor(5) as pool:
        results=list(pool.map(sql,map(admit,ids)))
    assert results.count("t")==4
    active,blocked=[ids[results.index(x)] for x in ("t","f")]
    assert sql(admit(active))=="t"
    assert sql(admit(active).replace("8,3","7,3"))=="f"
    sql("update pool_guard.plan set revision=2")
    assert sql(admit(blocked,2))=="f"
    close=f"set session authorization observer;select pool_guard.close_instance('{db}','{active}','{receipt}')"
    assert sql(close.replace("observer","deploy"))=="f"
    assert sql(close)==sql(close)=="t"
    assert sql(admit(active,2))==sql(admit(blocked))=="f"
    assert sql(admit(blocked,2))=="t"
    print("PASS concurrent rolling admission, independent closure, stale revision and closed boot")


if __name__=="__main__":
    with temporary_database() as private:
        verify(Database(private).sql)
