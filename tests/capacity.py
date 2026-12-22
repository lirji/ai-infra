"""合成容量门禁。只允许新建回环临时库和临时控制面，不接入运行中工作区或模型。"""
import argparse
import base64
import json
import math
import os
from pathlib import Path
import time
import xml.etree.ElementTree as ET

import budget
import check
from private_database import temporary_database
from rollup import setup

PROJECT="/admin/v1/projects/1"
WORKSPACE=PROJECT+"?view=HOME"
BILLING=PROJECT+"/ops/billing"
KEY="00000000-0000-0000-0000-000000000001"


def metric(values):
    ordered=sorted(values)
    return {f"p{n}":round(ordered[math.ceil(n*len(ordered)/100)-1],2) for n in (50,95,99)}


def seed(db,size,days):
    # 同一分钟多条、同一热项目、部分仅有回执。历史查询必须覆盖跨日边界，不能依赖插入顺序。
    started=time.monotonic()
    db.sql("""update deployment set provider='openai',model='gpt-4.1-mini'
        where id=(select deployment from route_revision where project=1 and revision=1)""")
    stamp=db.sql("select date_trunc('minute',now())")
    batch=20000
    for offset in range(0,size,batch):
        db.sql(f"""create temporary table fixture as
           select ('a'||lpad(to_hex(i),31,'0'))::uuid id,i,
           '{stamp}'::timestamptz-(i%{days})*interval '1 day' created
           from generate_series({offset+1},{min(offset+batch,size)})i;
           insert into reservation(id,project,started,budget,used,closed,held_usd,owner_key)
           select id,1,created,128,110,true,.00006,'{KEY}' from fixture where i%3<>0;
           insert into usage_record(id,project,key_id,revision,outcome,input_tokens,output_tokens,cached_tokens,created,duration_ms,first_ms)
           select id,1,'{KEY}',1,'SUCCEEDED',100,10,0,created,10+i%50,3 from fixture;
           insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace,client_tag,created)
           select id,1,'A','gpt-4.1-mini','test','a','fixed','generation',0,5,1,1,200,'test',
           case when i%7=0 then 'group-'||i%4 end,created from fixture where i%11=1;""")
        if size>=500000 and (offset+batch)%200000==0:
            print("seeded",offset+batch,"elapsed",round(time.monotonic()-started,1),"s",flush=True)
    db.sql("""insert into invoice_line(project,billed,model,kind,usd,digest)
        select 1,utc_billing_day(created),'gpt-4.1-mini','chat',count(*)*0.000056,repeat('d',64)
        from usage_record group by 2;
        analyze;""")
    print("seed",size,days,"UTC days",round(time.monotonic()-started,2),"s",flush=True)


PENDING = """select (select count(*) from usage_dirty),
                    (select count(*) from ledger_state where not ready)"""


def refresh(db, *, idle_timeout=5):
    before=time.monotonic()
    batches=0
    deadline=None
    for _ in range(500):
        counts=db.sql("select refresh_usage_days(),refresh_ledger_days()")
        if counts=="0|0":
            # 两个控制面都可能正在领取末批。用同一快照确认已提交的进度，不把跳锁当成完成。
            pending=db.sql(PENDING)
            if pending=="0|0":break
            now=time.monotonic()
            if deadline is None:deadline=now+idle_timeout
            if now>=deadline:
                raise TimeoutError(f"汇总领取持续为空，用量和账期待处理 {pending}")
            time.sleep(min(.1,deadline-now))
            continue
        deadline=None
        batches+=1
        if batches==1 or batches%10==0:
            print("refresh",batches,counts,round(time.monotonic()-before,2),"s",flush=True)
    else:
        raise TimeoutError(f"汇总超过批次上限，用量和账期待处理 {db.sql(PENDING)}")
    assert db.sql(PENDING)=="0|0"
    db.sql("analyze ledger_projection;analyze ledger_day;analyze usage_day_store")
    print("refresh complete",batches,round(time.monotonic()-before,2),"s",flush=True)


def statements(mapper,name):
    root=ET.parse("control/src/main/resources/mapper/"+mapper+".xml").getroot()
    def render(node):
        result=node.text or ""
        for item in node:
            if item.tag=="bind":
                assert item.attrib=={"name":"limit","value":"1"}
                result+=item.tail or ""
                continue
            assert item.tag=="include",item.tag
            result+=render(root.find("sql[@id='"+item.attrib["refid"]+"']"))+(item.tail or "")
        return result
    return render(root.find("select[@id='"+name+"']")).replace("#{p}","1")


def plan(db,name,query,*,setup_sql=""):
    result=json.loads(db.sql(setup_sql+"explain (analyze,buffers,format json) "+query))[0]
    out=dict(ms=round(result["Execution Time"],2),rows=0,scanned=0,seq=0,buffers=0)
    indices=set()
    def visit(node):
        loops=node["Actual Loops"]
        if loops and node.get("Index Name"):indices.add(node["Index Name"])
        if loops and node.get("Relation Name") in ("reservation","usage_record","decision_log","charge_review"):
            rows=loops*(node["Actual Rows"]+node.get("Rows Removed by Filter",0))
            out["scanned"]+=rows
            if node["Node Type"]=="Seq Scan":out["seq"]+=rows
        for child in node.get("Plans",[]):visit(child)
    top=result["Plan"]
    visit(top)
    out.update(rows=top["Actual Rows"],buffers=top["Shared Hit Blocks"]+top["Shared Read Blocks"])
    out["spill"]=top.get("Temp Read Blocks",0)+top.get("Temp Written Blocks",0)
    print(name,out,"indexes",sorted(indices),flush=True)
    return out,indices


def verify_cutoff_scan(db):
    # 取样日所有合成记录在同一时刻。传入稍晚的参数，空窗口不应先读完整日的明细再过滤。
    day,cutoff=db.sql("""select utc_billing_day(started),started+interval '1 microsecond'
        from reservation where project=1 order by started desc limit 1""").split("|")
    setup=f"""set plan_cache_mode=force_generic_plan;
        prepare boundary(timestamptz) as select * from calculate_ledger(1,'{day}',$1);"""
    empty,_=plan(db,"cutoff",f"execute boundary('{cutoff}')",setup_sql=setup)
    assert empty["rows"]==0 and empty["scanned"]==0,empty


def verify_plans(db,size,days):
    raw="""select billed,model,count(*) calls,sum(estimated_usd) amount,
       count(*) filter(where estimated_usd is null) unresolved from spend_line where project=1 group by 1,2"""
    projected="""select billed,model,sum(calls) calls,sum(amount) amount,sum(unresolved) unresolved
       from ledger_rows(1) where id is null group by 1,2"""
    start=time.monotonic()
    assert db.sql(f"""with raw as materialized ({raw}), cache as materialized ({projected})
      select count(*) from ((table raw except all table cache) union all (table cache except all table raw)) diff""")=="0"
    assert db.sql("select sum((measures).requests) from usage_day where project=1")==str(size)
    print("zero bidirectional differences",round(time.monotonic()-start,2),"s",flush=True)
    baseline,_=plan(db,"raw",raw)
    fast,_=plan(db,"grouped",projected)
    workspace,_=plan(db,"totals",statements("Store","totals"))
    first,used=plan(db,"home",statements("Store","home").replace("#{limit}","1"))
    assert "usage_seek" in used and first["scanned"]<=20 and first["seq"]==0,(first,used)
    report,_=plan(db,"billing",statements("OpsMapper","billing"))
    # 固定天数的投影与首页不应随原始请求量放大或落盘。
    backlog,_=plan(db,"backlog",statements("Store","backlog"))
    assert backlog["rows"]==backlog["scanned"]==0,backlog
    for stats in (workspace,first,fast,backlog):
        assert stats["spill"]==0 and stats["buffers"]<=4096+days*32,stats
    assert first["ms"]<100 and backlog["ms"]<100,(first,backlog)
    verify_cutoff_scan(db)
    recent,_=plan(db,"anomalies",statements("OpsMapper","anomalies"))
    plan(db,"digest","select ledger_fingerprint(false)")
    # 游标用同一时间戳下的一条深位记录，排除首屏与空页碰巧很快的情况。
    anchor=db.sql(f"""select created,id from usage_record where project=1 and created=(
        select created from usage_record where project=1 order by created desc,id offset {int(size*.8)} limit 1)
        order by id offset {size//days//2} limit 1""")
    stamp,key=anchor.split("|")
    deep,idx=plan(db,"seek",f"""select id from usage_record where project=1 and created='{stamp}'
        and id>'{key}' order by created desc,id limit 20""")
    assert "usage_seek" in idx and deep["scanned"]<=20 and deep["rows"]==20,(idx,deep)
    assert fast["scanned"]==workspace["scanned"]==0
    assert report["scanned"]<size//2 and recent["scanned"]<size*3//4
    assert baseline["scanned"]>=size and fast["ms"]<baseline["ms"]
    assert workspace["ms"]<100 and report["ms"]<300
    ordinary=json.loads(db.sql("select ledger_fingerprint(false)"))
    before=time.monotonic()
    rebuilt=json.loads(db.sql("set statement_timeout='60s'; select ledger_fingerprint(true)"))
    assert ordinary["drift"]==0 and ordinary==rebuilt
    print("PASS incremental and deep agree, deep seconds",round(time.monotonic()-before,3),flush=True)


def login(base,user="admin"):
    basic=base64.b64encode((user+":"+os.environ[user.upper()+"_PASSWORD"]).encode()).decode()
    with check.call(base+"/admin/v1/session?bootstrap=true",{},dict(Authorization="Basic "+basic,**{"X-Nexus":"console"}),raw=True) as resp:
        return {"Authorization":"Nexus "+json.load(resp)["id"],"Cookie":resp.headers["Set-Cookie"].split(";")[0],"X-Nexus":"console"}


def verify_http(base,db,size,trials,levels,rounds=1,mixed_users=False):
    headers=login(base)
    original=check.call(base+PROJECT,headers=headers)
    assert check.call(base+WORKSPACE,headers=headers)==dict(original,projects=[],models=[],keys=[],
        history=original["history"][:1],usage=original["usage"][:5])
    for path,label in ((WORKSPACE,"home"),(BILLING,"billing")):
        samples=[]
        for i in range(trials+3):
            t=time.monotonic()
            data=check.call(base+path,headers=headers)
            dt=(time.monotonic()-t)*1000
            if path==WORKSPACE:assert data["totals"]["requests"]==size and len(data["usage"])==5
            else:assert data["invoices"] and all(row["status"]=="MATCH" for row in data["invoices"])
            if i>=3:samples.append(dt)
        print("HTTP",label,len(samples),metric(samples),flush=True)
        assert metric(samples)["p95"]<(100 if label=="home" else 300)

    issues=[]
    if levels:
        from pressure import verify_pressure
        readers={"workspace":[headers],"billing":[headers]}
        if mixed_users:
            team,finance=login(base,"team"),login(base,"finance")
            readers["workspace"].append(team)
            readers["billing"].append(finance)
            check.call(base+WORKSPACE,headers=finance,status=403)
            check.call(base+BILLING,headers=team,status=403)
        issues=verify_pressure(base,db,size,readers,WORKSPACE,BILLING,metric,levels,rounds)
        if mixed_users:
            # 仅撤销合成库中为本轮添加的授权，原会话应立即失去项目访问权。
            db.sql("delete from tenant_member where tenant='alpha' and login in ('team','finance')")
            for path in (WORKSPACE,BILLING):
                for identity in (team,finance):
                    check.call(base+path,headers=identity,status=403)
            print("PASS mixed readers, cross-role denials, revocation with existing sessions")
        # 同时进入的同一项目、不同身份不可共用权限。第二个管理员也必须单独验证 Cookie。
        from concurrent.futures import ThreadPoolExecutor
        viewer=login(base,"viewer")
        other=login(base)
        wrong=dict(headers,Cookie=other["Cookie"])
        cases=[(path,who,status) for path in (WORKSPACE,BILLING)
               for who,status in ((headers,200),(viewer,403),(other,200),(wrong,401))]
        with ThreadPoolExecutor(len(cases)) as pool:
            pending=[pool.submit(check.call,base+path,headers=who,status=status) for path,who,status in cases]
            for result in pending:result.result()
        print("PASS simultaneous multi-session, role and cookie isolation")
    return issues


def run_stage(size,levels,rounds,mixed_users=False):
    days=90 if size<100000 else 365
    with temporary_database() as private:
        db=setup(private)
        seed(db,size,days)
        refresh(db)
        verify_plans(db,size,days)
        if mixed_users:
            db.sql("""insert into tenant_member(tenant,login,role) values
                ('alpha','team','MAINTAINER'),('alpha','finance','FINANCE')""")
        return budget.run(lambda base:verify_http(base,db,size,24 if size<100000 else 40,levels,rounds,mixed_users),
                          private=private,heap_mib=256,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2",
                             "MANAGEMENT_TRACING_ENABLED":"false","NEXUS_WORKSPACE":"capacity"})


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size",type=int,choices=[20000,100000,1000000],default=20000)
    parser.add_argument("--burst",action="store_true",help="预连接后分级发送 50、100、200、500 个请求")
    parser.add_argument("--rounds",type=int,choices=range(1,21),help="每档轮数，分别统计首轮和之后各轮")
    parser.add_argument("--check-slo",action="store_true",help="启用全部并发阶梯，默认 16 轮，检查拒绝数及首轮后的首页、费用 P95")
    parser.add_argument("--mixed-users",action="store_true",help="管理员、维护和财务账号按各自权限读取，负载结束后验证撤权")
    args=parser.parse_args(argv)
    if not __debug__:
        parser.error("验收需要启用 Python 断言")
    if args.check_slo and args.rounds==1:
        parser.error("--check-slo 至少需要两轮才能区分首轮和后续轮次")
    os.environ.setdefault("NEXUS_TEST_PG_BIN",str(Path(".local/private-pg/package/native/bin").resolve()))
    levels=[50,100,200,500] if args.burst or args.check_slo else [50]
    rounds=args.rounds or (16 if args.check_slo else 6 if args.burst else 1)
    issues=run_stage(args.size,levels,rounds,args.mixed_users)
    if args.check_slo:
        if issues:raise SystemExit("\n".join(issues))
        print("PASS burst SLO, no rejections, warm P95 workspace <= 100 ms and billing <= 300 ms")


if __name__=="__main__":
    main()
