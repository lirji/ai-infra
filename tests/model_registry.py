"""独立数据库登录验证训练、评估、候选和缓存的串行撤回。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from private_database import temporary_database
from rollup import Database
from task_purge import attempt


def verify(db):
    sql=db.sql
    sql(Path("runtime/model_registry.sql").read_text())
    sql("insert into model_registry.registry_scope(project,purpose) values(1,'qa')")
    for duty in ("right","build","evaluation","candidate","cache","withdraw","check"):
        sql(f"""create role op_{duty} login;
        grant usage on schema model_registry to op_{duty};
        grant execute on all functions in schema model_registry to op_{duty};
        insert into model_registry.registry_actor values(1,'qa','op_{duty}','{duty.upper()}')""")
    right,job,model,review,candidate,cache,other,event,late=[str(uuid4()) for _ in range(9)]
    def node(kind,ref,*parents,b="a",e=1):
        role="build" if kind in ("JOB","ARTIFACT") else kind.lower()
        return f"""set session authorization op_{role};
            select model_registry.register_node(1,'qa',{e},'{ref}','{kind}','{{{','.join(parents)}}}',
            repeat('{b}',64),'2099-01-01')"""
    def check(ref,kind="CANDIDATE",epoch=1):
        return f"set session authorization op_check; select model_registry.available(1,'qa',{epoch},'{ref}','{kind}',repeat('a',64))"
    sql(node("RIGHT",right))
    attempt(db,node("JOB",job,right,right),"INVALID_DEPENDENCY")
    attempt(db,node("JOB",job,right).replace("2099","2100"),"INVALID_DEPENDENCY")
    sql(node("JOB",job,right))
    sql(node("ARTIFACT",model,job))
    sql(node("ARTIFACT",other,job))
    attempt(db,node("EVALUATION",review,model,b="b"),"BINDING_MISMATCH")
    attempt(db,node("EVALUATION",review,model).replace("op_evaluation","op_build"),"WRONG_DUTY")
    sql(node("EVALUATION",review,model))
    attempt(db,node("CANDIDATE",candidate,other,review),"BINDING_MISMATCH")
    sql(node("CANDIDATE",candidate,model,review))
    sql(node("CACHE",cache,candidate))
    assert sql(check(candidate))=="t"
    assert sql(check(candidate).replace("'a',64","'b',64"))=="f"
    assert sql(check(candidate).replace("op_check","op_build"))=="f"
    attempt(db,"set session authorization op_build; delete from model_registry.dependency","permission denied")
    stop=f"set session authorization op_withdraw; select model_registry.withdraw(1,'qa','{right}','{event}')"
    with ThreadPoolExecutor(1) as pool:
        with db.unfinished(stop) as pending:
            assert pending==["2"]
            rejected=pool.submit(attempt,db,node("CACHE",late,candidate),"INVALID_SCOPE")
        rejected.result()
    assert sql(stop)=="2"
    assert sql(check(candidate))=="f"
    assert sql(check(cache,"CACHE",2))=="f"
    assert sql(check(job,"JOB",2))=="f"
    assert sql(f"select count(*) from model_registry.dependency where revoked='{event}'")=="7"
    attempt(db,node("CACHE",late,candidate,e=2),"INVALID_DEPENDENCY")
    attempt(db,node("RIGHT",right,e=2),"duplicate key")


if __name__=="__main__":
    with temporary_database() as private:
        verify(Database(private))
    print("PASS registry actor, immutable dependencies, independent review, cache revocation")
