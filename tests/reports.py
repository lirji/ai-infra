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
from command_replay import send,events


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
    assert (datetime.fromisoformat(snapshot["points"][-1]["bucket"].replace("Z","+00:00"))-datetime.fromisoformat(snapshot["points"][0]["bucket"].replace("Z","+00:00"))).seconds==3540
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


def verify_home(sql):
    def compare(p):
        current=check.manage("?view=HOME",p=p,user="admin")
        legacy=check.manage(p=p,user="admin")
        expected=dict(legacy,history=legacy["history"][:1],models=[],keys=[],usage=legacy["usage"][:5],projects=[])
        assert current==expected,[key for key in set(current)|set(expected) if current.get(key)!=expected.get(key)]
    compare(1)
    sql("""update usage_record set trace_id=repeat('e',32),queue_ms=4,admission_ms=2,header_ms=5,
           upstream_status=200,replica=1,strategy='least' where project=2""")
    compare(2)
    sql("""insert into route_revision(project,revision,deployment,idem,baseline,percent)
        select 2,2,deployment,gen_random_uuid(),1,25 from route_revision where project=2 and revision=1""")
    compare(2)
    sql("delete from route_revision where project=2 and revision=2")
    check.manage("?view=HOME",p=2,user="viewer",status=403)
    check.manage("?view=HOME",p=1,user="team",status=403)
    assert check.manage("?view=HOME",p=2,user="team")["usage"]
    print("PASS home equality including time, trace, costs, empty rows, rollouts and member permissions")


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
            return [dict(r,started=datetime.fromisoformat(r["started"].replace("Z","+00:00")) if r["started"] else None) for r in rows]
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


def verify_anomalies(db):
    # 交错两个模型，包含相同时间、跨天不足百条、日中极值、部分首日和最近五十条截断。
    db.sql("""with d as (insert into deployment(id,project,provider,model)
           values(gen_random_uuid(),1,'mock','different') returning id)
           insert into route_revision(project,revision,deployment,idem) select 1,87,id,gen_random_uuid() from d;
        insert into usage_record(id,project,key_id,revision,outcome,input_tokens,output_tokens,created)
        select ('f'||lpad(to_hex(i),31,'0'))::uuid,1,'00000000000000000000000000000001',
            case when i%4=0 then 87 else 1 end,'SUCCEEDED',case when i%79=0 then 9000 else i%20+10 end,3,
            date_trunc('day',now(),'UTC')-(case when i<300 then 30 when i<400 then 29 else i%5+1 end)*interval '1 day'
            +((i%23)*interval '1 hour')
        from generate_series(1,7200)i""")
    def compare():
        raw=json.loads(db.sql("""with history as (
            select id,model,created,input_tokens::bigint+output_tokens tokens from effective_usage
            where project=1 and created>now()-interval '30 days' and input_tokens is not null and output_tokens is not null
        ), samples as (select *,avg(tokens) over w baseline,stddev_samp(tokens) over w deviation,count(*) over w n
          from history window w as (partition by model order by created,id rows between 100 preceding and 1 preceding))
        select json_agg(s) from (select id,model,date_trunc('milliseconds',created) as created,tokens,round(baseline) usual from samples
          where n>=20 and tokens>greatest(2*baseline,baseline+3*deviation) order by samples.created desc,id limit 50) s"""))
        items=check.manage("/ops/billing",p=1,user="admin")["anomalies"]
        def instants(rows):
            return [dict(r,created=datetime.fromisoformat(r["created"].replace("Z","+00:00"))) for r in rows]
        diff=[(x,y) for x,y in zip(instants(items),instants(raw or [])) if x!=y]
        assert raw and len(items)==len(raw) and not diff,(len(items),len(raw or []),diff[:2])
    compare()
    db.sql("select refresh_ledger_days();select refresh_ledger_days()")
    compare()
    db.sql("""delete from usage_record where created>=date_trunc('day',now(),'UTC')-interval '3 days' and revision in(87,1) and project=1;
        update usage_record set created=created-interval '25 hours' where project=1 and input_tokens=9000""")
    compare()
    db.sql("select refresh_ledger_days();select refresh_ledger_days()")
    compare()
    db.sql("delete from usage_record where project=1 and input_tokens in (9000,100)")
    assert check.manage("/ops/billing",p=1,user="admin")["anomalies"]==[]
    print("PASS bounded 100-row token windows, first partial UTC day, sparse history, multiple models and stale changes")


def verify_revocation(db):
    from concurrent.futures import ThreadPoolExecutor
    # 先让一个合法请求停在权限检查之后。撤权后的同名请求必须重新开始授权快照。
    sql=db.sql
    for path,table in (("?view=HOME","route_revision"),("/ops/billing","ledger_projection")):
        def read(status=200):
            return check.manage(path,p=1,user="admin",status=status)
        def enable(value):
            sql(f"update tenant set enabled={value} where code=(select tenant from project where id=1)")
        with ThreadPoolExecutor(1) as pool:
            try:
                with db.unfinished(f"lock table {table} in access exclusive mode",commit=False):
                    previous=pool.submit(read)
                    query="select r.revision" if table=="route_revision" else "with spending"
                    check.wait(lambda:sql(f"""select count(*) from pg_locks l join pg_stat_activity a using(pid)
                        where relation='{table}'::regclass and not granted and a.query like '%{query}%'""")!="0")
                    enable("false")
                    read(403)
                    check.manage(path,p=1,user="viewer",status=403)
                assert previous.result()
                read(403)
            finally:
                enable("true")
        assert read()
    print("PASS late requests cannot join a snapshot started before revocation")


def review_value(sql,project,actor,minimum=5):
    # 仅模拟受控复核方回执，单工单夹具用于验证投影，不是真实主体计数。
    sql(f"""insert into task_value_review(receipt,cost_stamp,snapshot_digest,min_subjects,difference_safe,valid_until)
        select gen_random_uuid(),g.cost_stamp,task_value_digest(s),{minimum},true,now()+interval '1 hour'
        from task_value_snapshot s join feature_grant g using(project,tenant_ref,app)
        where s.project={project} and g.subject_ref='{actor}' and g.action='COST_READ'
        on conflict do nothing""")


def verify_task_value(sql):
    path="/ops/billing/task-costs/value?app=support&start=0&end=50&basis=confirmed"
    check.manage(path,user="finance",status=403)
    sql("""insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision)
        select 2,'beta',s,'support','COST_READ',now()+interval '1 hour',1 from unnest(array['finance','viewer']) s""")
    check.manage(path,user="finance",status=404)
    sql("""insert into task_value_snapshot(project,tenant_ref,app,start_at,end_at,cutoff,revision,version,window_version,report)
        select 2,'beta','support',0,50,100,i,repeat(i::text,64),repeat('a',64),
          jsonb_build_object('decision',case when i=1 then 'REVIEW' else 'HOLD' end)
        from generate_series(1,2)i""")
    check.manage(path,user="finance",status=404)
    review_value(sql,2,"finance",4)
    check.manage(path,user="finance",status=404)
    sql("update task_value_review set min_subjects=5,difference_safe=false")
    check.manage(path,user="finance",status=404)
    sql("update task_value_review set difference_safe=true")
    assert check.manage(path,user="finance")["revision"]==2
    sql("update task_value_review set revoked_at=now()")
    check.manage(path,user="finance",status=404)
    sql("update task_value_review set revoked_at=null,valid_until=now()")
    check.manage(path,user="finance",status=404)
    sql("""update task_value_review set valid_until=now()+interval '1 hour';
           create temporary table saved_cost as select * from feature_grant where subject_ref='finance' and action='COST_READ';
           delete from feature_grant where subject_ref='finance' and action='COST_READ';
           insert into feature_grant select * from saved_cost""")
    check.manage(path,user="finance",status=404)
    review_value(sql,2,"finance")
    assert check.manage(path,user="finance")["revision"]==2
    sql("""update task_value_snapshot set report=report || '{"roi":"7.4","private":"x","counts":{"aiOnly":1,"salary":9}}'
           where project=2 and revision=1""")
    check.manage(path+"&version="+"1"*64,user="finance",status=404)
    review_value(sql,2,"finance")
    old=check.manage(path+"&version="+"1"*64,user="finance")
    assert old["decision"]=="HOLD" and old["reasonCodes"]==["LEGACY_RECALC_REQUIRED"]
    assert old["roi"] is None and old["counts"]["aiOnly"] is None
    assert "salary" not in old["counts"] and "private" not in old
    # 即使复核端误批异常历史行，也不能在允许键下夹带私有原文。
    for malformed in (dict(knownUsd=dict(salary=1)),dict(counts=[dict(salary=1)]),
                      dict(reasonCodes=["PRIVATE_NOTE"]),dict(economics=dict(knownExpensesNano=dict(TOOLS="private")))):
        body=json.dumps(dict(decision="HOLD",calculator="episode-4",**malformed))
        sql(f"update task_value_snapshot set report='{body}' where project=2 and revision=1")
        review_value(sql,2,"finance")
        check.manage(path+"&version="+"1"*64,user="finance",status=404)
    check.manage(path,user="admin",status=403)
    check.manage(path,user="viewer",status=403)
    check.manage(path,p=1,user="finance",status=403)
    check.manage(path.replace("support","other"),user="finance",status=403)
    check.manage(path.replace("confirmed","estimated"),user="finance",status=400)
    sql("""insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision)
        select 2,'beta',s,'support','TASK_READ',now()+interval '1 hour',1 from unnest(array['admin','finance']) s;
        insert into task_identity(project,tenant_ref,app,task_ref,mapping_revision,opened_at)
        values(2,'beta','support','t42','r1',1);
        insert into task_timeline(project,task_id,version,cutoff,business_state,assisted,complete,steps)
        select 2,id,repeat('2',64),100,'SOLVED',false,true,'[]' from task_identity where project=2""")
    task="/tasks?app=support"
    check.manage(task,user="finance",status=403)
    check.manage(task,p=1,user="admin",status=403)
    check.manage(task+"&limit=51",user="admin",status=400)
    row,=check.manage(task+"&taskRef=t42",user="admin")["items"]
    assert "steps" not in row and "knownUsd" not in row
    detail="/tasks/"+row["taskId"]+"?app=support"
    assert check.manage(detail,user="admin")==dict(row,steps=[])
    assert check.manage(task+"&state=OPEN",user="admin")==dict(items=[])
    check.manage(detail.replace("support","other"),user="admin",status=403)
    def add_task(ref,opened):
        sql(f"""with task as (
          insert into task_identity(project,tenant_ref,app,task_ref,mapping_revision,opened_at)
          values(2,'beta','support','{ref}','r1',{opened}) returning id)
          insert into task_timeline(project,task_id,version,cutoff,business_state,assisted,complete,steps)
          select 2,id,repeat('2',64),100,'SOLVED',false,true,'[]' from task""")
    add_task("newer",4)
    first=check.manage(task+"&limit=1",user="admin")
    assert first["items"][0]["taskRef"]=="newer"
    add_task("between",3)
    page=task+"&cursor="+first["nextCursor"]
    assert check.manage(page,user="admin")["items"]==[row]
    check.manage(page+"&state=OPEN",user="admin",status=409)
    for params in ("&from=-1","&to=0","&from=4&to=4","&from=5&to=3"):
        check.manage(task+params,user="admin",status=400)
    interval=task+"&from=1&to=4&limit=1"
    scoped=check.manage(interval,user="admin")
    assert scoped["items"][0]["taskRef"]=="between"
    nxt="&cursor="+scoped["nextCursor"]
    assert check.manage(interval+nxt,user="admin")==dict(items=[row])
    check.manage(task+nxt,user="admin",status=409)
    check.manage(interval.replace("to=4","to=5")+nxt,user="admin",status=409)
    sql("update feature_grant set revision=revision+1 where project=2")
    check.manage(page,user="admin",status=409)
    verify_deep_pages(sql,first["items"][0]["taskId"])
    # 固定首屏后并发写同时间戳数据，遍历旧游标时既不漏旧键也不能混入新键。
    from concurrent.futures import ThreadPoolExecutor
    for i in range(8):
        add_task("before-"+str(i),2)
    frozen=check.manage(task+"&limit=50",user="admin")["items"]
    page=check.manage(task+"&limit=2",user="admin")
    seen=page["items"][:]
    with ThreadPoolExecutor(2) as pool:
        writing=pool.submit(lambda:[add_task("during-"+str(i),2) for i in range(4)])
        while page.get("nextCursor"):
            page=check.manage(task+"&limit=2&cursor="+page["nextCursor"],user="admin")
            seen.extend(page["items"])
            assert len(seen)<=len(frozen)
        writing.result()
    assert seen==frozen and len({v["taskId"] for v in seen})==len(frozen)==11
    assert len(check.manage(task+"&limit=50",user="admin")["items"])==15
    verify_failure_cases(sql,row["taskId"])
    sql("update feature_grant set valid_until=now() where project=2")
    check.manage(path,user="finance",status=403)
    check.manage(detail,user="admin",status=403)
    print("PASS task value billing scope, grant expiry, application, history and latest HOLD")


def verify_deep_pages(sql,task_id):
    """大单仅允许分页，两个并发读者独立遍历相同修订并检查 HTTP 实际字节数。"""
    import time
    import math
    from concurrent.futures import ThreadPoolExecutor
    sql(f"""update task_timeline set steps=(select jsonb_agg(jsonb_build_object(
         'stepRef',i::text,'runRef',case when i%2=0 then 'even' else 'odd' end,
         'refs',jsonb_build_object('policyVersion',repeat('p',110),'evidenceSetRef',repeat('e',110)))
         order by i) from generate_series(1,4000) i) where task_id='{task_id}'""")
    path="/tasks/"+task_id
    check.manage(path+"?app=support",user="admin",status=413)
    credential="admin:"+os.environ["ADMIN_PASSWORD"]
    auth={"Authorization":"Basic "+base64.b64encode(credential.encode()).decode(),"X-Nexus":"console"}
    def walk(filtered):
        base=check.admin+"2"+path+"/steps?app=support&limit=50"+("&runRef=even" if filtered else "")
        cursor=""
        rows=[]
        times=[]
        sizes=[]
        while True:
            start=time.monotonic()
            with check.call(base+cursor,headers=auth,raw=True) as response:
                data=response.read()
            times.append((time.monotonic()-start)*1000)
            sizes.append(len(data))
            page=json.loads(data)
            assert len(data)<=1024*1024 and len(page["items"])==50
            rows.extend(int(item["stepRef"]) for item in page["items"])
            if not page.get("nextCursor"):
                break
            assert len(rows)<4000
            cursor="&cursor="+page["nextCursor"]
        step=2 if filtered else 1
        assert rows==list(range(step,4001,step))
        return times,max(sizes)
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(walk,[False,True]))
    times=sorted(t for values,_ in results for t in values)
    p95,p99=[times[math.ceil(len(times)*fraction)-1] for fraction in (.95,.99)]
    print(f"PASS deep pages {len(times)} requests, P95 {p95:.1f} ms, P99 {p99:.1f} ms, max {max(x[1] for x in results)} bytes")
    assert p95<=500 and p99<=1500


def verify_failure_cases(sql,task):
    """复现重复转接、缺少权限、错误关单和复发。"""
    from concurrent.futures import ThreadPoolExecutor
    def post(data,path="",status=200,user="admin",key=None,lost=False):
        auth=user+":"+os.environ[user.upper()+"_PASSWORD"]
        return send(check.admin+"2/failures"+path,data,{"X-Nexus":"console",
            "Authorization":"Basic "+base64.b64encode(auth.encode()).decode(),
            "Idempotency-Key":key or str(uuid.uuid4())},status,lost)
    def read():
        row,=check.manage("/failures?app=support&topic=refund",user="admin")["items"]
        return row
    signal=dict(app="support",taskId=task,topic="refund",source="HANDOFF",eventId=str(uuid.uuid4()),
                severity=3,observed=dict(authorized=True,available=True,sourceExists=False),evidence="ref")
    post(signal,status=403)
    sql("""insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision)
        select 2,'beta',s,'support','CASE_REVIEW',now()+interval '1 hour',1 from unnest(array['admin','team']) s""")
    intake=str(uuid.uuid4())
    with ThreadPoolExecutor(2) as pool:
        a,lost=pool.map(lambda drop:post(signal,key=intake,lost=drop),[False,True])
    assert lost is None
    b=post(signal,key=intake)
    post(dict(signal,severity=2),key=intake,status=409)
    assert events(sql,2,"FAILURE_CASE",a["caseId"])==1
    assert a==b and read()["revision"]==1
    post(dict(signal,severity=2),status=409)
    post(dict(signal,app="other"),status=403)
    post(dict(signal,taskId=str(uuid.uuid4()),eventId=str(uuid.uuid4())),status=404)
    review="/"+a["caseId"]+"/review"
    verify="/"+a["caseId"]+"/verify"
    body=dict(app="support",expectedRevision=1,action="TRIAGED",owner="admin",cause="MISSING_SOURCE",evidence="r")
    key=str(uuid.uuid4())
    post(body,review,key=key,lost=True)
    assert post(body,review,key=key)==a
    post(dict(body,evidence="different"),review,409,key=key)
    assert events(sql,2,"FAILURE_CASE",a["caseId"])==2
    post(body,review,409)
    post(dict(body,expectedRevision=2,action="ASSIGNED"),review)
    post(dict(body,expectedRevision=3,action="FIXED",fix="v2"),review)
    decision=dict(body,expectedRevision=4,action="VERIFIED",fix="v2",beforeRun="old",afterRun="new",
                  originalPassed=True,neighbors={"n1":True})
    post(decision,verify,409)
    post(dict(decision,neighbors={"n1":False}),verify,400,"team")
    post(dict(decision,fix="other"),verify,409,"team")
    verify_key=str(uuid.uuid4())
    post(decision,verify,200,"team",verify_key,True)
    assert post(decision,verify,200,"team",verify_key)==a
    post(dict(decision,afterRun="other"),verify,409,"team",verify_key)
    assert events(sql,2,"FAILURE_CASE",a["caseId"])==5
    assert read()["state"]=="VERIFIED"
    post(signal)
    assert read()["revision"]==5
    post(dict(signal,eventId=str(uuid.uuid4()),severity=4))
    row=read()
    assert row["state"]=="REOPENED" and row["recurrences"]==1 and row["severity"]==4
    other=post(dict(signal,eventId=str(uuid.uuid4()),observed=dict(authorized=True,available=False)))
    post(body,"/"+other["caseId"]+"/review",409)
    verify_task_ops(sql)
    assert not check.manage("/failures?app=support",user="admin")["items"]
    post(dict(signal,eventId=str(uuid.uuid4())),status=404)
    sql("delete from feature_grant where project=2 and action='CASE_REVIEW'")
    check.manage("/failures?app=support",user="admin",status=403)
    print("PASS failure intake, replay, independent verification, recurrence and revocation")


def verify_task_ops(sql):
    path="/ops/task-diagnostics?app=support&node=A&start=100&end=200"
    check.manage(path,user="admin",status=403)
    sql("""insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision)
        select 2,'beta',s,'support','OPS_EXPLAIN',now()+interval '1 hour',1
        from unnest(array['admin','finance']) s""")
    check.manage(path,user="admin",status=403)
    sql("""insert into task_ops_window(ops_stamp,project,tenant_ref,subject_ref,app,node,start_at,end_at,receipt,valid_until)
        select ops_stamp,project,tenant_ref,subject_ref,app,'A',100,200,gen_random_uuid(),valid_until
        from feature_grant where project=2 and action='OPS_EXPLAIN';
        with decisions as (
          insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,
              status,trace,created)
          select gen_random_uuid(),2,n,'hidden','test','a','fixed','memory',125,ms,1,1,st,'hidden',to_timestamp(at_s)
          from (values('A',100,9,200),('A',199,15,503),('A',200,50,503),('B',150,60,500)) x(n,at_s,ms,st)
          returning id)
        insert into task_request_link select d.id,2,t.id,1 from decisions d cross join task_identity t
          where t.project=2 and t.task_ref='t42'""")
    check.manage(path,user="finance",status=403)
    for invalid in (path.replace("A","B"),path.replace("100","101"),path.replace("support","other")):
        check.manage(invalid,user="admin",status=403)
    assert check.manage(path,user="admin")==dict(requests=2,failures=1,p95Millis=15)
    sql("select block_task(2,'beta','support','t42',gen_random_uuid(),1)")
    assert check.manage(path,user="admin")==dict(requests=0,failures=0,p95Millis=None)
    sql("update feature_grant set revision=2 where project=2 and action='OPS_EXPLAIN'")
    check.manage(path,user="admin",status=403)
    sql("""delete from feature_grant where project=2 and action='OPS_EXPLAIN';
           delete from task_request_link where request_id in (select id from decision_log where trace='hidden');
           delete from decision_log where trace='hidden'""")
    print("PASS task diagnostics scope, fixed time boundaries, redaction, blocking and regrant")


def verify_analysis_jobs(db, task):
    """真实 HTTP 受理、并发重投、失租回收、取消与授权代次变化。"""
    from concurrent.futures import ThreadPoolExecutor
    root="/analysis-jobs"
    app=dict(app="support")
    target=dict(app,taskId=task["taskId"],targetRevision=task["revision"],expectedRevision=0)
    def post(key,path="",body=target,status=202,lost=False):
        credential="admin:"+os.environ["ADMIN_PASSWORD"]
        headers={"Authorization":"Basic "+base64.b64encode(credential.encode()).decode(),
                 "X-Nexus":"console","Idempotency-Key":key}
        return send(check.admin+"1"+root+path,body,headers,status,lost)
    def read(job,status=200):
        return check.manage(root+"/"+job+"?app=support",p=1,user="admin",status=status)
    key=str(uuid.uuid4())
    with ThreadPoolExecutor(2) as pool:
        a,lost=pool.map(lambda drop:post(key,lost=drop),[False,True])
    assert lost is None and a==post(key)
    job=a["jobId"]
    assert read(job)["state"]=="QUEUED"
    post(key,body=dict(target,targetRevision=999),status=409)
    action=dict(app,expectedRevision=1)
    assert events(db.sql,1,"TASK_ANALYSIS",job)==1
    post(job,"/"+job+"/run",action,200,True)
    result=post(job,"/"+job+"/run",action,200)
    assert result["result"]==dict(steps=2,failed=0,pending=0,notDelivered=0)
    assert result["state"]=="COMPLETED" and result["revision"]==3
    post(job,"/"+job+"/run",dict(action,expectedRevision=2),409)
    assert events(db.sql,1,"TASK_ANALYSIS",job)==2
    cancel=str(uuid.uuid4())
    another=post(str(uuid.uuid4()))["jobId"]
    post(cancel,"/"+another+"/cancel",action,200,True)
    assert post(cancel,"/"+another+"/cancel",action,200)["state"]=="CANCELED"
    post(cancel,"/"+another+"/cancel",dict(action,expectedRevision=2),409)
    assert events(db.sql,1,"TASK_ANALYSIS",another)==2
    post(another,"/"+another+"/run",action,409)
    stale=post(str(uuid.uuid4()))["jobId"]
    db.sql(f"""update analysis_job set state='RUNNING',epoch=1,revision=2,lease_until=now()-interval '1 second'
               where id='{stale}'""")
    post(stale,"/"+stale+"/run",dict(app,expectedRevision=2),409)
    assert read(stale)["revision"]==3
    assert post(stale,"/"+stale+"/run",dict(app,expectedRevision=3),200)["state"]=="COMPLETED"
    frozen=post(str(uuid.uuid4()))["jobId"]
    stop=f"select change_execution_switch('ANALYSIS',1,false,'{uuid.uuid4()}')"
    assert db.sql(stop)==db.sql(stop)=="2"
    post(str(uuid.uuid4()),status=503)
    post(frozen,"/"+frozen+"/run",action,503)
    assert read(frozen)["state"]=="EXPIRED"
    assert read(job)["state"]=="COMPLETED"
    assert db.sql("select change_execution_switch('ANALYSIS',2,true,gen_random_uuid())")=="3"
    assert db.sql(stop)=="2"
    post(frozen,"/"+frozen+"/run",action,409)
    assert post(str(uuid.uuid4()),"/"+frozen+"/cancel",action,200)["state"]=="CANCELED"
    assert db.sql("select count(*) from execution_switch_log where channel='ANALYSIS'")=="2"
    db.sql("update feature_grant set revision=revision+1 where project=1 and action='TASK_READ'")
    read(job,404)
    post(key,status=409)
    active=post(str(uuid.uuid4()))["jobId"]
    post(active,"/"+active+"/run",action,200)
    print("PASS analysis commands, ownership, replay, cancellation and lease recovery")
    return active


def verify_task_pipeline(db):
    from tempfile import TemporaryDirectory
    from task_export import sample
    from task_value import run
    from unittest.mock import patch
    with TemporaryDirectory() as tmp, patch.dict(os.environ,TASK_DB_PORT=db.cmd[db.cmd.index("-p")+1],
            TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=db.env["PGPASSWORD"]):
        from v9_evaluation import canonical,digest
        from task_economics import CATEGORIES
        import json
        spec,snapshot,pin=sample(Path(tmp)/"input")
        report=run(spec,snapshot,pin,1,expected=0)
        source=json.loads(spec.read_text())
        source["finance"]=dict(schema="task-economics/1",currency="USD",revision="f1",evidenceRef="book",
            coverage=sorted(CATEGORIES),laborNanoPerSecond=100,investmentNano=1000000,
            qualityRef="control",qualityPassed=True,lines=[],
            cohort=[dict(taskRef="t42",stratum="normal",severity="NONE",evidenceRef="ticket")],
            controls=[dict(stratum="normal",nanoPerTask=13000000,evidenceRef="sample")])
        spec.write_text(canonical(source))
        full=run(spec,snapshot,digest(source),1,expected=1)
    db.sql("""insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision)
              select 1,'alpha','admin','support',action,now()+interval '1 hour',1
              from unnest(array['TASK_READ','COST_READ']) action""")
    task,=check.manage("/tasks?app=support&taskRef=t42",user="admin",p=1)["items"]
    detail=check.manage("/tasks/"+task["taskId"]+"?app=support",user="admin",p=1)
    steps="/tasks/"+task["taskId"]+"/steps?app=support&limit=1"
    first=check.manage(steps,user="admin",p=1)
    after=steps+"&cursor="+first["nextCursor"]
    second=check.manage(after,user="admin",p=1)
    assert "nextCursor" not in second and first["items"]+second["items"]==detail["steps"]
    check.manage(after+"&runRef=other",user="admin",p=1,status=409)
    # 原修订号在重建后保持不变，翻页必须另外核对该应用的修复水位。
    db.sql("insert into task_projection_repair(project,version,input_digest,affected) "
           "select project,version,repeat('a',64),1 from task_value_snapshot where project=1 limit 1")
    check.manage(after,user="admin",p=1,status=409)
    after=steps+"&cursor="+check.manage(steps,user="admin",p=1)["nextCursor"]
    db.sql("update task_page set expires_at=now() where project=1")
    check.manage(after,user="admin",p=1,status=409)
    assert detail["businessState"]=="SOLVED" and detail["steps"][1]["refs"]["delivery"]=="DELIVERED"
    assert detail["steps"][1]["parentRef"]=="plan" and "knownUsd" not in detail
    path="/ops/billing/task-costs/value?app=support&start=1798761600&end=1798848000&basis=confirmed"
    review_value(db.sql,1,"admin")
    current=check.manage(path,user="admin",p=1)
    assert current==dict(full,cutoff=1798934400) and current["roi"]=="1"
    assert current["economics"]["costPerResolutionUsd"]=="0.012"
    value=check.manage(path+"&version="+report["version"],user="admin",p=1)
    assert value==dict(report,cutoff=1798934400) and value["counts"]["aiOnly"]==1
    assert value["roi"] is None and value["reasonCodes"]==["FINANCE_GAP"]
    # 切代后只用业务结单实际引用的送达凭据计算独立解决，不向财务端返回凭据内容。
    stream=str(uuid.uuid4())
    db.sql(f"""insert into task_source_checkpoint(stream_id,project,tenant_ref,app,source_ref,mapping_revision,active,page_required)
             values('{stream}',1,'alpha','support','support-app','m1',true,true)""")
    with TemporaryDirectory() as tmp, patch.dict(os.environ,TASK_DB_PORT=db.cmd[db.cmd.index("-p")+1],
            TASK_DB_USER="nexus",TASK_DB_NAME="postgres",TASK_DB_PASSWORD=db.env["PGPASSWORD"]):
        args=sample(Path(tmp)/"v2",stream)
        assert run(*args,1,stage="RESUME")["decision"]=="STAGED"
        updated=run(*args,1,expected=2)
    check.manage(path,user="admin",p=1,status=404)
    review_value(db.sql,1,"admin")
    published=check.manage(path,user="admin",p=1)
    assert published==dict(updated,cutoff=1798934400) and published["calculator"]=="episode-4"
    assert published["counts"]["aiOnly"]==published["counts"]["matureSolved"]==1
    assert "proof-42" not in json.dumps(published)
    assert published["counts"]["unattributed"]==0 and "contact-42" not in json.dumps(published)
    assert check.manage(path+"&version="+full["version"],user="admin",p=1)["roi"]=="1"
    active=verify_analysis_jobs(db,task)
    cursor=check.manage(steps,user="admin",p=1)["nextCursor"]
    # 调岗必须重新授予功能权限。即便原授权修订未变，旧游标和核查作业也不得复活。
    db.sql("""select sync_task_membership(1,'alpha','admin',1,'person','member','support',true,
            now()+interval '1 hour',gen_random_uuid())""")
    check.manage(steps,user="admin",p=1,status=403)
    db.sql("update feature_grant set org_revision=1 where project=1 and subject_ref='admin' and tenant_ref='alpha'")
    check.manage(steps+"&cursor="+cursor,user="admin",p=1,status=409)
    check.manage("/analysis-jobs/"+active+"?app=support",user="admin",p=1,status=404)
    cursor=check.manage(steps,user="admin",p=1)["nextCursor"]
    # 先收到调入，迟到的调出只补齐水位，不恢复旧授权或游标。
    def receive(revision,active):
        return db.sql(f"""select receive_task_membership(1,'alpha','admin',{revision},'person','member','ops',
                           {active},now()+interval '1 hour',gen_random_uuid())""")
    assert receive(3,True)=="1"
    for url in (steps,path):
        check.manage(url,user="admin",p=1,status=403)
    assert receive(2,False)=="3"
    check.manage(steps,user="admin",p=1,status=403)
    db.sql("update feature_grant set org_revision=3 where project=1 and subject_ref='admin' and tenant_ref='alpha'")
    check.manage(steps+"&cursor="+cursor,user="admin",p=1,status=409)
    cursor=check.manage(steps,user="admin",p=1)["nextCursor"]
    from task_queue_scope import verify as verify_queue
    verify_queue(db,task,steps,cursor)
    cursor=check.manage(steps,user="admin",p=1)["nextCursor"]
    request=str(uuid.uuid4())
    for _ in range(2):
        db.sql(f"select block_task(1,'alpha','support','t42','{request}',1)")
    check.manage("/analysis-jobs/"+active+"?app=support",user="admin",p=1,status=404)
    for url in (steps,steps+"&cursor="+cursor,"/tasks/"+task["taskId"]+"?app=support",path,path+"&version="+report["version"]):
        check.manage(url,user="admin",p=1,status=404)
    assert check.manage("/tasks?app=support",user="admin",p=1)["items"]==[]
    db.sql("""insert into task_recovery(recovery_id,project,tenant_ref,app,image_revision,control_revision,
          image_digest,manifest_digest,valid_until) values(gen_random_uuid(),1,'alpha','support',1,2,
          repeat('a',64),repeat('b',64),now()+interval '1 hour')""")
    for url in ("/tasks?app=support",steps,path,path+"&version="+report["version"]):
        check.manage(url,user="admin",p=1,status=403)
    print("PASS pinned three exports + step tree + PostgreSQL + authorized HTTP timeline and value")


def verify(base,db):
    check.admin=base+"/admin/v1/projects/"
    verify_task_value(db.sql)
    verify_task_pipeline(db)
    verify_live(db.sql)
    verify_home(db.sql)
    verify_cursors(db.sql)
    verify_billing(db)
    verify_anomalies(db)
    verify_revocation(db)
    from impact_release import verify as verify_impact
    verify_impact(db.sql)


if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):
        os.environ[name+"_PASSWORD"]=secrets.token_hex(22)
    os.environ.setdefault("NEXUS_TEST_PG_BIN",str(Path(".local/private-pg/package/native/bin").resolve()))
    with temporary_database() as private:
        budget.run(lambda base:verify(base,Database(private)),private=private,
                   extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"})
