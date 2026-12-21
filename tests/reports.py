"""验证公开报表接口的筛选、分页和权限。所有样本只进入短期数据库。"""
import base64
import json
import os
import uuid
import secrets
from datetime import datetime
from pathlib import Path

import budget
import check
from private_database import temporary_database
from rollup import Database


def verify_live(sql):
    live="/ops/live"
    def read(user="admin",project=2):
        return check.manage(live,user=user,p=project)
    empty=read()
    assert set(empty)=={"points","nodes","patterns","clusters","matches","lanes","savings"}
    assert len(empty["points"])==60 and empty["savings"]["embedding"] is None
    assert all(r["p95"] is None and r["ttft"] is None and r["calls"]==0 for r in empty["points"])
    sql("""insert into gateway_node values('A',1,2,3,4,now());
      insert into api_key(id,project,digest,label,expires) values
        ('00000000-0000-0000-0000-000000000002',2,repeat('e',64),'sample',now()+interval '1 day');
      insert into usage_record(id,project,key_id,revision,outcome,duration_ms,first_ms,input_tokens,output_tokens,created)
        select gen_random_uuid(),2,'00000000-0000-0000-0000-000000000002',1,
           case when i=1 then 'FAILED' else 'SUCCEEDED' end,100*i,10*i,2,1,now()-interval '3 minutes'
        from generate_series(1,2)i;
      insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,
          status,trace,similarity,threshold,topic_hash,cluster_id,phrase_id,cache_task,quarantined,embedding_tokens)
        select gen_random_uuid(),p,'A','mock','test','a','fixed','memory',125,9,1,1,404,'test',
            0.95123,0.93,'key','cluster','phrase','task',true,10 from generate_series(1,2)p;
      insert into batch_cipher(id,payload,project,birth,priority,waiting,worker,failed,uncertain,work_units)
        values(repeat('a',64),'t',2,extract(epoch from now())::bigint-10,1,2,'A',3,1,12);
      insert into embedding_day select 2,(now() at time zone 'UTC')::date,'model'||i,100*i,1 from generate_series(1,2)i""")
    snapshot=read()
    assert len(snapshot["nodes"])==1 and snapshot["nodes"][0]["workers"]==2
    assert read("viewer")["nodes"]==[]
    check.manage(live,p=1,user="viewer",status=403)
    assert len(snapshot["points"])==60
    rows=[r for r in snapshot["points"] if r["calls"]]
    assert len(rows)==1 and {k:v for k,v in rows[0].items() if k!="bucket"}==dict(
        service_ms=300,calls=2,tokens=6,errors=1,p95=200,ttft=10)
    assert all(r["bucket"].endswith(".000+08:00") for r in snapshot["points"])
    assert (datetime.fromisoformat(snapshot["points"][-1]["bucket"])-datetime.fromisoformat(snapshot["points"][0]["bucket"])).seconds==3540
    assert snapshot["patterns"]==[dict(node="A",source="memory",calls=1,errors=1,ms=9,saved=.000000125)]
    assert snapshot["clusters"]==[dict(cluster_id="cluster",cache_task="task",variants=1,calls=1,hits=1,
                                        similarity=.9512,threshold=.93,blocked=1)]
    assert len(snapshot["matches"])==1 and snapshot["matches"][0]["rejected_by"] is None
    assert snapshot["matches"][0]["created"].endswith("+08:00") and snapshot["nodes"][0]["seen"].endswith("+08:00")
    assert snapshot["savings"]==dict(gross=.000000125,tracked=.000000125,cache_cost=.0000002,
                                       unknown_embeddings=0,blocked=1,embedding=.000006,unresolved=2)
    lane=snapshot["lanes"][0]
    assert lane.pop("age")>=10 and lane==dict(priority=1,batches=1,units=12,waiting=2,running=1,failed=3,uncertain=1)
    print("PASS live report seven sections, empty windows, minute series, multiple models and admin-only nodes")


def verify_cursors(sql):
    run=str(uuid.uuid4())
    sql(f"""insert into invoice_line(project,billed,model,kind,usd,digest)
        select 1,'2025-03-01'::date+d,'样本-'||lpad(i::text,3,'0'),kind,1,repeat('e',64)
        from generate_series(0,1)d,generate_series(1,11)i,unnest(array['chat','embedding'])kind;
        insert into suite_run(id,project,digest,dataset,reports,pairs)
        select '{run}',1,'example',jsonb_agg(jsonb_build_object('group',case when i%2=1 then 'Go' else 'Java' end,
            'prompt','题目'||i,'answer','答案') order by i),
            '[{{"model":"a","ids":[0,2],"scores":[0,1]}}]'::jsonb,'[{{"valid":true}}]'::jsonb
        from generate_series(0,1200)i""")
    def get(url,status=200,p=1):
        return check.manage(url,status=status,user="admin",p=p)
    path="/ops/billing/lines?span=month&start=2025-03-01"
    initial=get(path)
    second=get(path+"&page=2")
    cursor=initial["next"]
    assert get(path+"&cursor="+cursor)==second
    get(path+"&cursor=unknown",400)
    get(path+"&cursor="+cursor+"&filter=EXCEPTION",400)
    get(path+"&cursor="+cursor,400,2)
    get(path.replace("03-01","04-01")+"&cursor="+cursor,400)
    sql("""insert into invoice_line(project,billed,model,kind,usd,digest)
         values(1,'2025-03-03','排序提前','chat',1,repeat('e',64))""")
    assert get(path+"&page=2")!=second and get(path+"&cursor="+cursor)==second
    rows=initial["rows"]
    page=initial
    while page["more"]:
        page=get(path+"&cursor="+page["next"])
        rows.extend(page["rows"])
    assert len(rows)==len({(x["billed"],x["model"],x["kind"]) for x in rows})==44
    path=f"/platform/cases?run={run}&category=Java"
    auth={"Authorization":"Basic "+base64.b64encode(("admin:"+os.environ["ADMIN_PASSWORD"]).encode()).decode()}
    def read(url):
        with check.call(check.admin+"1"+url,headers=auth,raw=True) as response:
            return json.load(response),response.headers.get("X-Nexus-Next")
    first,key=read(path)
    assert json.loads(first[1]["scores"])==dict(a=1) and first[1]["question"]=="题目2"
    assert get(path+"&page=2")==get(path+"&cursor="+key)
    get(path.replace("Java","Go")+"&cursor="+key,400)
    get(path.replace(run,str(uuid.uuid4()))+"&cursor="+key,400)
    get(path+"&cursor="+cursor,400)
    get(path+"&cursor="+key,400,2)
    get(path+"&cursor=*",400)
    samples=first
    while key:
        chunk,key=read(path+"&cursor="+key)
        samples.extend(chunk)
    assert [r["sample"] for r in samples]==list(range(0,1201,2))
    assert json.loads(samples[-1]["pair"])=={"valid":True}
    sql(f"update suite_run set dataset='[]' where id='{run}'")
    assert get(path)==[] and sql(f"select count(*) from suite_sample where run='{run}'")=="0"
    print("PASS 44 invoice keys, 601 samples, inserted predecessor, legacy offsets, cursor scope and projection refresh")


def verify_billing(db):
    import ledger
    db.sql("""insert into api_key(id,project,digest,label,expires)
        values('00000000000000000000000000000001',1,repeat('f',64),'fixture',now()+interval '1 day')""")
    ledger.seed(db)
    db.sql("""insert into usage_record(id,project,key_id,revision,outcome,input_tokens,output_tokens,cached_tokens,created)
        select gen_random_uuid(),1,'00000000000000000000000000000001',1,'SUCCEEDED',100,12,0,now()-interval '30 days'+gap
        from (values(interval '-1 hour'),(interval '1 hour'),(interval '4 days'))g(gap)""")
    def aggregate(query):
        return json.loads(db.sql("select json_agg(x) from ("+query+") x"))
    def verify_snapshot():
        data=check.manage("/ops/billing",p=1,user="admin")
        assert data["invoices"]==aggregate("""select * from billing_compare where project=1
            order by billed desc,model,kind limit 200""")
        assert data["periods"]==aggregate("""select span,period::text billed,lines,estimate,invoice usd,
            exceptions,incomplete,differences,missing_invoice,missing_estimate,unresolved,delta
            from billing_period where project=1 order by period desc,span""")
        assert data["costs"]==aggregate("""select s.model,d.client_tag,s.key_id,k.label,'未分配' department,'未分配' principal,
            count(*) calls,sum(estimated_usd) amount,
            case when count(*)=count(estimated_usd) then sum(estimated_usd)/nullif(count(*) filter(where outcome='SUCCEEDED'),0) end unit_cost,
            sum(pending) pending,count(*) filter(where estimated_usd is null) unresolved
            from spend_line s left join decision_log d using(project,id) left join api_key k on k.project=s.project and k.id=s.key_id
            where s.project=1 and s.started>=now()-interval '30 days' group by s.model,d.client_tag,s.key_id,k.label""")
        assert data["costs"][0]["calls"]==2
        expected_pending=aggregate("""select s.id,started,model,pending,s.outcome,c.digest,c.proposed,u.upstream_status,
            count(*) over(partition by s.project,s.billed,s.model) open_count,
            case when c.proposed is not null then '可复核差额'
             when not exists(select from invoice_line l where l.project=s.project and l.model=s.model and l.billed=s.billed and l.kind='chat')
              then '缺供应商账单' else '需核实请求明细' end check_reason
            from spend_line s left join charge_candidate c using(project,id) left join usage_record u using(project,id)
            where s.project=1 and s.estimated_usd is null order by started desc,s.id limit 200""")
        def instants(rows):
            return [dict(r,started=datetime.fromisoformat(r["started"]) if r["started"] else None) for r in rows]
        assert instants(data["pending"])==instants(expected_pending)
        return data
    expected=verify_snapshot()
    assert any(x["proposed"] is not None for x in expected["pending"])
    ledger.refresh(db)
    assert expected==verify_snapshot()
    db.sql("""insert into charge_review(project,id,usd,digest,actor,note)
        select project,id,proposed,digest,'user','fixture' from charge_candidate where project=1""")
    assert len(verify_snapshot()["pending"])==len(expected["pending"])-1
    print("PASS invoice, daily/weekly/monthly, pending, candidate, rolling 30 days and charge review match source views")


def verify(base,db):
    check.admin=base+"/admin/v1/projects/"
    verify_live(db.sql)
    verify_cursors(db.sql)
    verify_billing(db)


if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):
        os.environ[name+"_PASSWORD"]=secrets.token_hex(22)
    os.environ.setdefault("NEXUS_TEST_PG_BIN",str(Path(".local/private-pg/package/native/bin").resolve()))
    with temporary_database() as private:
        budget.run(lambda base:verify(base,Database(private)),private=private,
                   extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"})
