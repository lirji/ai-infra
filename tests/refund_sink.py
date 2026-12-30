"""真实临时 PostgreSQL 接收受权段，模拟发送者仍持有旧授权。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
from private_database import temporary_database
from rollup import Database
from task_purge import attempt
from refund_delivery_cases import Delivery,canonical,digest


def verify(db):
    sql=db.sql
    sql(Path("runtime/refund_sink.sql").read_text())
    sql("""create role sender login; create role reviewer login; create role writer login;
        grant usage on schema refund_sink to sender,reviewer,writer;
        grant execute on function refund_sink.accept_part(bytea) to sender,writer;
        grant insert(id,tenant,partition_ref,scope_digest,version,valid_from,valid_to,source_digest) on refund_sink.policy_rule to writer;
        grant execute on function refund_sink.review_policy(uuid,text) to writer,reviewer;
        grant execute on function refund_sink.withdraw_policy(uuid) to reviewer;
        grant insert(delivery,sender,author,binding,rule_id,scope_digest,paid_at,rule_version,parts,expires) on refund_sink.approval to reviewer;
        grant execute on function refund_sink.withdraw(text) to reviewer""")
    fixture=Delivery()
    fixture.setUp()
    fixture.approval.update(author="writer",reviewer="reviewer")
    rule=fixture.data["registry"][0]
    scope=digest(["shop","p","customer",rule["policy"],rule["scope"],rule["conditionDigest"],rule["view"]])
    def draft(version,start,end):
        ref=uuid4()
        sql(f"""set session authorization writer;
             insert into refund_sink.policy_rule(id,tenant,partition_ref,scope_digest,version,valid_from,valid_to,source_digest)
             values('{ref}','shop','p','{scope}','{version}',{start},{end},'{digest(rule)}')""")
        return ref
    def review(ref):
        return f"set session authorization reviewer; select refund_sink.review_policy('{ref}','{digest(rule)}')"
    ref_id=draft("new",rule["start"],rule["end"])
    assert sql(review(ref_id).replace("authorization reviewer","authorization writer"))=="f"
    assert sql(review(ref_id))=="t"
    assert sql(review(draft("old",0,rule["start"])))=="t"
    assert sql(review(draft("overlap",rule["start"]-1,rule["end"])))=="f"
    first,second=[draft(v,rule["end"],rule["end"]+100) for v in ("next","competing")]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(sql,[review(first),review(second)]))==["f","t"]
    def register(ref,paid=rule["start"]):
        fixture.approval["deliveryRef"]=ref
        fixture.sent.clear()
        assert fixture.check()["status"]=="CONFIRMED"
        rows=fixture.sent.copy()
        pins=[digest(row) for row in rows]
        sql(f"""set session authorization reviewer;
            insert into refund_sink.approval(delivery,sender,author,binding,rule_id,scope_digest,paid_at,rule_version,parts,expires)
            values('{ref}','sender','writer','{digest(fixture.approval)}','{ref_id}','{scope}',{paid},'{rows[0]["policyVersion"]}',
                   array{pins},now()+interval '1 minute')""")
        return rows
    def call(row):
        raw=canonical(row).encode().hex()
        return f"set session authorization sender; select refund_sink.accept_part(decode('{raw}','hex'))"
    def send(row):
        proof=sql(call(row))
        if not proof:
            raise PermissionError()
        return proof
    def withdraw(ref):
        return f"set session authorization reviewer; select refund_sink.withdraw('{ref}')"
    assert not sql(call(register("past",rule["start"]-1)[0]))
    assert not sql(call(register("end",rule["end"])[0]))
    rows=register("first")
    assert not sql(call(rows[1]))
    assert not sql(call(rows[0]).replace("authorization sender","authorization writer"))
    attempt(db,"set session authorization sender; select * from refund_sink.received","permission denied")
    bad=deepcopy(rows[-1])
    bad["claim"]["value"]["minor"]+=1
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(send,[rows[0]]*2))==[digest(rows[0])]*2
    assert send(rows[1])==digest(rows[1])
    assert not sql(call(bad))
    assert fixture.check(send=send)["lastConfirmed"]==3
    assert sql("select count(*) from refund_sink.received")=="3"
    rows=register("stop")
    def interrupted(row):
        receipt=send(row)
        if row["sequence"]==1:
            assert sql(withdraw("stop"))=="t"
        return receipt
    result=fixture.check(send=interrupted)
    assert (result["status"],result["lastConfirmed"])==("STOPPED",1)
    assert sql("select sum(bytes) from refund_sink.received where delivery='stop'")==str(len(canonical(rows[0]).encode()))
    rows=register("race")
    with ThreadPoolExecutor(1) as pool:
        with db.unfinished(withdraw("race")):
            rejected=pool.submit(sql,call(rows[0]))
        assert not rejected.result()
    assert sql("select count(*) from refund_sink.received where delivery='race'")=="0"
    # 在已有旧票的库安装站点闸门。历史摘要可查，不能替旧票补签代际。
    legacy=register("legacy")
    sql(Path("runtime/site_authority.sql").read_text())
    sql("insert into site_guard.authority values('p','sender',1,'ACTIVE',null)")
    sql(Path("runtime/refund_site.sql").read_text())
    sql("grant execute on function refund_sink.last_confirmed(text,text) to sender,writer")
    attempt(db,call(legacy[0]),"WRITER_FENCED")
    rows=register("site")
    query=f"set session authorization sender; select refund_sink.last_confirmed('site','{rows[0]['authorization']}')"
    assert sql(query)=="0"
    assert send(rows[0])==digest(rows[0])
    assert sql(query)=="1" and not sql(query.replace("sender","writer"))
    assert not sql(query.replace(rows[0]["authorization"],"0"*64))
    # 旧请求在冻结事务后苏醒，回迁到同名登录也不能续传。
    with ThreadPoolExecutor(1) as pool:
        with db.unfinished("update site_guard.authority set phase='DRAIN',next_writer='writer'"):
            blocked=pool.submit(attempt,db,call(rows[1]),"WRITER_FENCED")
        blocked.result()
    sql("update site_guard.authority set phase='ACTIVE',next_writer=null,epoch=3")
    attempt(db,call(rows[1]),"WRITER_FENCED")
    assert sql(withdraw("site"))=="t" and sql(query)=="1"
    rows=register("source")
    assert send(rows[0])==digest(rows[0])
    assert sql(f"set session authorization reviewer;select refund_sink.withdraw_policy('{ref_id}')")=="t"
    assert not sql(call(rows[1]))
    assert sql(review(ref_id))=="f"
    print("PASS independent receiver, reordered and forged segments, ACK replay and withdrawal race")


if __name__=="__main__":
    with temporary_database() as private:
        verify(Database(private))
