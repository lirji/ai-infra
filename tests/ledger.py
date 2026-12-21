"""以原始计费视图为独立裁判，临时库同时核对回源、汇总、并发和摘要。"""
import os
import json
from pathlib import Path
from private_database import temporary_database
from rollup import setup,usage
from concurrent.futures import ThreadPoolExecutor
import time

SOURCE="""
with expected as (
 select s.project,coalesce(s.billed,'-infinity') billed,s.model,s.key_id,d.client_tag,
        count(*) calls,count(*) filter(where s.outcome='SUCCEEDED') succeeded,
        sum(s.estimated_usd) amount,sum(s.pending) pending,
        count(*) filter(where s.estimated_usd is null) unresolved
 from spend_line s left join decision_log d using(project,id)
 where s.project=1 group by 1,2,3,4,5
), actual as (
 select project,billed,model,key_id,client_tag,calls,succeeded,amount,pending,unresolved
 from ledger_rows(1) where id is null
), waiting as (
 select project,coalesce(billed,'-infinity') billed,id,model,started,outcome,pending
 from spend_line where project=1 and estimated_usd is null
), unresolved as (
 select project,billed,id,model,started,outcome,pending from ledger_rows(1) where id is not null
)
select count(*) from (
 (table expected except all table actual) union all (table actual except all table expected)
) diff;
"""

def compare(db):
    assert db.sql(SOURCE)=="0"
    assert db.sql(SOURCE.replace("table expected","table waiting").replace("table actual","table unresolved"))=="0"
    assert db.sql("select count(*) from ledger_rows(2)")=="0"


def refresh(db):
    for _ in range(10):
        if db.sql("select refresh_ledger_days()")=="0":break
    assert db.sql("select count(*) from ledger_state where not ready")=="0"
    compare(db)


def seed(db):
    db.sql("""update deployment set provider='openai',model='gpt-4.1-mini' where id=(
                 select deployment from route_revision where project=1 and revision=1);
        insert into reservation(id,project,started,budget,held_usd,owner_key)
        select lpad(i::text,32,'0')::uuid,1,'2025-01-31 23:59Z',128,.01,'00000000000000000000000000000001'
        from generate_series(1,3)i;
        insert into usage_record(id,project,key_id,revision,outcome,input_tokens,output_tokens,cached_tokens,created)
        select lpad(i::text,32,'0')::uuid,1,'00000000000000000000000000000001',1,
          case when i=2 then 'FAILED' else 'SUCCEEDED' end,case when i!=2 then i end,
          case when i!=2 then 1 end,case when i!=2 then 0 end,
          case when i!=6 then '2025-02-01 00:01Z'::timestamptz end
        from generate_series(1,6)i where i!=3;
        insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace,client_tag)
          values('00000000000000000000000000000001',1,'A','a','a','a','a','a',0,5,1,1,200,'b','alpha');
        insert into invoice_line(project,billed,model,kind,usd,digest)
          values(1,'2025-01-31','gpt-4.1-mini','chat',.003,repeat('f',64));
        insert into embedding_day values(1,'2025-01-31','vector',234,0);
        select refresh_usage_days()""")


def verify_cutoffs(db):
    """独立以原始账本过滤，核对预留优先、无预留回执和无时间记录的汇总与待核明细。"""
    assert db.sql("""set timezone='America/Los_Angeles';
        with cases as (
            select * from (values ('2025-01-31'::date),('2025-02-01'),('-infinity')) days(d)
            cross join (values (null::timestamptz),('-infinity'),('infinity'),
                ('2025-01-31 23:58:59.999999Z'),('2025-01-31 23:59Z'),('2025-01-31 23:59:00.000001Z'),
                ('2025-02-01 00:00Z'),('2025-02-01 00:01Z'),('2025-02-01 00:01:00.000001Z')) times(cutoff)
        ), lines as (
            select c.*,s.*,t.client_tag from cases c join spend_line s on coalesce(s.billed,'-infinity')=c.d
            left join decision_log t on t.project=s.project and t.id=s.id
            where s.project=1 and (c.cutoff is null or s.started>=c.cutoff)
        ), expected as (
            select cutoff,project,d,model,key_id,client_tag,count(*),count(*) filter(where outcome='SUCCEEDED'),
                sum(estimated_usd),sum(pending),count(*) filter(where estimated_usd is null),
                null::uuid,null::timestamptz,null::text
            from lines group by 1,2,3,4,5,6
            union all
            select cutoff,project,d,model,null,null,null,null,null,pending,null,id,started,outcome
            from lines where estimated_usd is null
        ), actual as (
            select c.cutoff,e.* from cases c cross join lateral calculate_ledger(1,c.d,c.cutoff) e
        )
        select count(*) from ((table expected except all table actual)
            union all (table actual except all table expected)) diff""")=="0"
    print("PASS 27 day and cutoff combinations, exact boundary, pending rows and null timestamps")


def verify_projection_coverage(db):
    """逐项制造损坏后回滚。就绪日期必须能独立核验，仍待刷新的投影要从事实重新计算。"""
    query="select ledger_fingerprint(true)"
    first=json.loads(db.sql(query))
    assert first["drift"]==0
    for name,mutation in (
        ("sample content","update ledger_sample set tokens=tokens+7000"),
        ("sample gap","delete from ledger_sample where billed='2025-02-01'"),
        ("extra sample","insert into ledger_sample select project,billed,gen_random_uuid(),model,created,tokens,needs_history,usual from ledger_sample limit 1"),
        ("absent total","delete from usage_day_store where project=1 and billed='2025-02-01'"),
        ("absent null date","delete from usage_day_store where project=1 and billed='-infinity'"),
        ("incorrect reference","update ledger_day set usage_reference.requests=999 where project=1 and billed='2025-02-01'"),
        ("missing reference","update ledger_day set usage_reference=null where project=1 and billed='2025-02-01'"),
    ):
        changed=json.loads(db.sql("begin;"+mutation+";"+query+"; rollback;"))
        assert changed["drift"]>0,name
    stale=json.loads(db.sql("begin;update ledger_day set refreshed=null; delete from ledger_sample;"+query+"; rollback;"))
    assert stale==first
    # 同一 UTC 日期的平移不改变数量和末日。客户端归属一律跟随实际计费日。
    for field,mutation in (
        ("usage","update usage_record set created=created+interval '30 seconds' where created is not null"),
        ("usage","update usage_record set duration_ms=11, first_ms=10"),
        ("usage","update usage_record set key_id='00000000000000000000000000000002'"),
        ("holds","update reservation set started=started+interval '1 second'"),
        ("holds","update reservation set owner_key=null"),
        ("holds","update decision_log set client_tag='zeta' where client_tag='alpha'"),
        ("usage","insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace,client_tag) select lpad('6',32,'0')::uuid,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace,'null-day' from decision_log limit 1"),
        ("invoices","update invoice_line set digest=repeat('a',64)"),
    ):
        changed,rebuilt=db.sql("""begin;set local timezone='Asia/Taipei';
            insert into api_key(id,project,digest,label,expires) values
            ('00000000000000000000000000000002',1,repeat('f',64),'other',now()+interval '1 day');"""
            +mutation+""";select ledger_fingerprint(false);
            do $$ begin while refresh_ledger_days()>0 loop null; end loop; end $$;
            set local timezone='America/Los_Angeles';select ledger_fingerprint(true);rollback;""").splitlines()
        result=json.loads(changed)
        assert result[field]!=first[field] and result["watermark"]==first["watermark"],mutation
        assert result==json.loads(rebuilt) and not result["drift"],mutation
    assert json.loads(db.sql(query))==first
    print("PASS sample, day and reference integrity, request times, attribution, null date, UTC and rebuilt signatures")


def verify_digests(db):
    def digest(deep=False):
        return json.loads(db.sql(f"select ledger_fingerprint({str(deep).lower()})"))
    db.sql("select refresh_usage_days()")
    first=digest()
    assert first["drift"]==0 and first==digest(True)
    db.sql("update usage_record set input_tokens=input_tokens+1 where id='00000000000000000000000000000004'")
    changed=digest()
    assert changed["usage"]!=first["usage"] and first["watermark"]==changed["watermark"]
    assert changed==digest(True)
    refresh(db)
    assert digest()==changed
    db.sql("select refresh_usage_days()")
    original=db.sql("select generation from usage_day_store where project=1 and billed='2025-02-01'")
    db.sql("""update usage_day_store set measures.requests=42 where project=1 and billed='2025-02-01'""")
    assert digest()["drift"]==1 and digest(True)["drift"]==1
    db.sql(f"""update usage_day_store set measures=null,generation=gen_random_uuid() where generation='{original}';
        select refresh_usage_days()""")
    assert digest()["drift"]==0
    db.sql("update ledger_projection set amount=999 where project=1 and billed='2025-02-01' and id is null")
    assert digest(True)["drift"]>=2
    db.sql("update ledger_day set refreshed=null where billed='2025-02-01'")
    refresh(db)
    assert digest(True)==changed
    db.sql("update invoice_line set usd=.0029; update embedding_day set tokens=251")
    edits=digest()
    assert edits["invoices"]!=changed["invoices"] and edits["embedding"]!=changed["embedding"]
    assert edits==digest(True)
    refresh(db)
    assert edits==digest() and edits["drift"]==0
    print("PASS incremental and deep digests, historical edits, cached totals and projection corruption")


def verify(db):
    seed(db)
    compare(db)
    verify_cutoffs(db)
    with db.unfinished("select refresh_ledger_days()",commit=False) as result:
        assert int(result[0])>=3
        assert db.sql("select refresh_ledger_days()")=="0"
        compare(db)
    assert db.sql("select count(*) from ledger_state where ready")=="0"
    refresh(db)
    # 用量尚未提交时写入跨午夜的同号预留。另一条请求仍能写入，已领取日期不能抹掉后来变更。
    with ThreadPoolExecutor(1) as pool:
        with db.unfinished(usage(19,"2025-07-10")):
            writer=pool.submit(db.sql,f"insert into reservation(id,project,started,budget,held_usd) values('{19:032x}',1,'2025-07-09',1,0.001)")
            deadline=time.monotonic()+1
            while db.sql("select count(*) from pg_stat_activity where wait_event='advisory'")=="0":
                assert time.monotonic()<deadline and not writer.done()
                time.sleep(.01)
            db.sql(usage(20,"2025-07-09"))
            db.sql("select refresh_ledger_days()")
        writer.result()
    compare(db)
    refresh(db)
    db.sql(usage(21,"2025-07-09"))
    with db.unfinished("select refresh_ledger_days()"):
        db.sql(usage(22,"2025-07-09"))
    assert db.sql("select ready from ledger_state where billed='2025-07-09'")=="f"
    compare(db)
    refresh(db)
    print("PASS concurrent midnight pairing, independent ordinal and late writes")
    verify_projection_coverage(db)
    verify_digests(db)
    changes=[
        "update decision_log set client_tag='beta'",
        "delete from decision_log",
        """insert into charge_review(project,id,usd,digest,actor,note)
           values(1,'00000000000000000000000000000002',.005,repeat('f',64),'test','test')""",
        "update charge_review set usd=.004",
        "delete from charge_review",
        "update openai_text_rate set input_usd=0.5 where model='gpt-4.1-mini'",
        "update reservation set started='2024-12-31 23:59:59Z' where id='00000000000000000000000000000001'",
        "delete from reservation where id='00000000000000000000000000000002'",
        "update usage_record set created='2025-06-01Z' where created is null",
        "delete from usage_record where id='00000000000000000000000000000001'",
        """insert into reservation(id,project,started,budget,held_usd)
           values('00000000000000000000000000000004',1,'2025-02-12Z',24,.005)""",
        "update usage_record set input_tokens=200 where id='00000000000000000000000000000004'",
        "update reservation set held_usd=null where id='00000000000000000000000000000003'",
        "update deployment set provider='mock' where project=1 and model='gpt-4.1-mini'",
        "truncate usage_record,charge_review cascade"
    ]
    for query in changes:
        db.sql(query)
        compare(db)
        current=json.loads(db.sql("select ledger_fingerprint(false)"))
        refresh(db)
        assert current["drift"]==0 and current==json.loads(db.sql("select ledger_fingerprint(true)")),query
    print("PASS ledger two-way equality across edits, UTC crossings, null dates, price, tags, reviews, rollback and reset")


if __name__=="__main__":
    os.environ.setdefault("NEXUS_TEST_PG_BIN",str(Path(".local/private-pg/package/native/bin").resolve()))
    with temporary_database() as private:
        verify(setup(private))
