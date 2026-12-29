"""独立临时 PostgreSQL 验证热点项目限流、增量刷新与冷副本完整性。"""
import os,secrets,subprocess,shutil
from concurrent.futures import ThreadPoolExecutor
import check,private_database,budget

def verify_replicas(base,private,execute):
    import tempfile,time
    from pathlib import Path
    port,password=private
    def observed():
        data=check.call(base+"/actuator/prometheus",raw=True).read().decode()
        return sorted(int(float(line.split()[-1])) for line in data.splitlines()
                      if line.startswith("nexus_policy_apply_seconds_count{"))
    # 手工确认的两个节点都只产生一个新版本样本，过时回执和重复心跳不计入。
    assert observed()==[1,1],observed()
    with tempfile.TemporaryDirectory() as directory:
        executable=Path(directory)/"policy"
        subprocess.run(["go","test","-c","-o",str(executable),"."],cwd="gateway",check=True)
        env=dict(PATH=os.environ["PATH"],PGPASSWORD=password,CONTROL_SERVICE_TOKEN=budget.TOKEN,
                 NEXUS_TEST_POLICY_BASE=base,NEXUS_TEST_LISTENER_PORT=str(port))
        nodes=[]
        try:
            execute("delete from policy_receipt")
            for secondary in ("0","1"):
                nodes.append(subprocess.Popen([str(executable),"-test.run","^TestPolicyReplica$"],
                    env=dict(env,NEXUS_SECONDARY=secondary)))
            def confirmed():
                assert all(node.poll() is None for node in nodes)
                return execute("select count(*) from policy_receipt r join policy p using(version)")=="2"
            check.wait(confirmed)
            # 预热签发与订阅连接。以数据库内时间测从最新版本写入到两个网关均确认的较慢值。
            check.wait(lambda:execute("select count(*) from pg_stat_activity where application_name in ('nexus-policy-A','nexus-policy-B')")=="2")
            values=[]
            for _ in range(24):
                execute("update policy set version=version+1")
                until=time.monotonic()+5
                while not confirmed():
                    assert time.monotonic()<until
                    time.sleep(.01)
                values.append(float(execute("""select extract(epoch from max(policy_receipt.seen-version_at))*1000
                     from policy_receipt join policy using(version)""")))
            assert observed()==[26,26],observed()
            p95=sorted(values)[22]
            print(f"PASS independent gateways samples={len(values)} p95={p95:.1f}ms max={max(values):.1f}ms")
            assert 0<p95<500,values
            # B 离线期间连续发布两版。过期确认不能覆盖 A，也不能让集群虚报已同步。
            nodes[1].terminate()
            nodes[1].wait(timeout=10)
            previous=int(execute("select version from policy"))
            for offset in (1,2):
                execute("update policy set version=version+1")
                check.wait(lambda:execute("select version from policy_receipt where node='A'")==str(previous+offset))
            assert int(execute("select ack from cluster_policy_state"))<=previous
            nodes[1]=subprocess.Popen([str(executable),"-test.run","^TestPolicyReplica$"],
                                      env=dict(env,NEXUS_SECONDARY="1"))
            check.wait(confirmed)
            check.call(base+f"/internal/v1/snapshots/acks?node=B&version={previous+1}",{},budget.HEADERS,409)
            check.wait(lambda:int(execute("select ack from cluster_policy_state"))==previous+2)
            assert observed()==[27,28],observed()
            print("PASS replica restart, skipped version and delayed acknowledgement")
        finally:
            for node in nodes:
                if node.poll() is None:node.terminate()
            for node in nodes:node.wait(timeout=10)


def verify(base,private):
    port,password=private
    check.admin=base+"/admin/v1/projects/"
    sql=shutil.which("psql") or "/opt/homebrew/opt/libpq/bin/psql"
    cmd=[sql,"-XAtq","-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p",str(port),"-U","nexus","postgres"]
    env={"PGPASSWORD":password}
    def execute(query):
        return subprocess.check_output(cmd+["-c",query],env=env,text=True).strip()
    def admin(path,p=1,status=200):
        return check.manage(path,status=status,p=p,user="admin")

    subprocess.run(["go","test","-count=1","-run","^(TestPolicyListener|TestDecisionDelivery)$","."],cwd="gateway",
        env=dict(os.environ,PGPASSWORD=password,NEXUS_TEST_LISTENER_PORT=str(port)),check=True)
    # 控制面按节点确认，旧版共享回执不能覆盖已切换节点。用真实事务测试乱序和过期。
    execute("""update policy set version=version+3;
        insert into gateway_node select n,version,0,0,0,now() from policy cross join (values('A'),('B')) t(n)""")
    version=int(execute("select version from policy"))
    def ack(node,n,status=200):
        check.call(base+f"/internal/v1/snapshots/acks?node={node}&version={n}",{},budget.HEADERS,status)
    ack("A",version)
    ack("B",version-1)
    ack("A",version-1,409)
    ack("B",version+1,409)
    assert int(execute("select ack from cluster_policy_state"))==version-1
    ack("B",version)
    assert int(execute("select ack from cluster_policy_state"))==version
    execute("update policy_receipt set seen=now()-interval '20 seconds' where node='B'")
    assert int(execute("select ack from cluster_policy_state"))==0
    ack("B",version)
    assert int(execute("select ack from cluster_policy_state"))==version
    print("PASS independent receipts, stale, out of order and recovered")
    verify_replicas(base,private,execute)
    # 一个任务持续锁等待时，另一个任务要真实提交。持锁覆盖第一次超时，释放后等待下一次成功。
    from rollup import Database
    def gauges():
        with check.call(base+"/actuator/prometheus",raw=True) as response:
            rows=response.read().decode().splitlines()
        return {line.split()[0]:float(line.split()[-1]) for line in rows
                if line.startswith(("nexus_summary_","nexus_maintenance_","nexus_relay_last_success_seconds"))}
    def task(name,field="last_success_seconds"):
        return f'nexus_maintenance_{field}{{task="{name}"}}'
    def failures(name):return task(name,"errors_total")
    def run_when_locked(table,query,blocked,peer):
        with Database(private).unfinished("lock table "+table+" in access exclusive mode",commit=False):
            def waiting():
                return execute("select count(*) from pg_stat_activity where wait_event_type='Lock' and query like '%"+query+"%'")=="1"
            check.wait(waiting)
            before=gauges()
            if blocked=="usage":
                execute("insert into ledger_day(project,billed) values(1,'2001-01-01')")
                check.wait(lambda:execute("select refreshed is not null from ledger_day where project=1 and billed='2001-01-01'")=="t")
            def independent():
                current=gauges()
                return (current[failures(blocked)]>before[failures(blocked)] and
                        current[task(peer)]>before[task(peer)] and
                        current["nexus_relay_last_success_seconds"]>before["nexus_relay_last_success_seconds"])
            check.wait(independent)
            assert gauges()[task(blocked)]==before[task(blocked)]
        check.wait(lambda:gauges()[task(blocked)]>before[task(blocked)])
    run_when_locked("usage_dirty","refresh_usage_days","usage","ledger")
    run_when_locked("gateway_ticket","delete from gateway_ticket","tickets","sessions")
    print("PASS bounded lock failures, ledger, session and relay progress, recovery after release")
    check.wait(lambda:gauges().get('nexus_summary_refreshed_days_total{task="ledger"}',0)>0)
    for label in ("usage","ledger"):
        assert gauges()[f'nexus_summary_pending_days{{task="{label}"}}']>=0
    # 大量同一账号事件中查找陌生环境与最近告警，验证真实规划器选择和读取行数。
    import json
    execute("""insert into console_event(workspace,login,actor,event,client_ip,device,browser,warning)
        select 'bench','one','one','LOGIN','local','Linux','Firefox',i%100=0 from generate_series(1,30000)i;
        analyze console_event""")
    for predicate,index in [
        ("event='LOGIN' and client_ip='local' and device='Linux' and browser='Other' and occurred>now()-interval '30 days'", "console_event_environment"),
        ("warning and occurred>now()-interval '24 hours' order by occurred desc,id desc","console_event_warning")]:
        query="select id from console_event where workspace='bench' and login='one' and "+predicate+" limit 1"
        plan=json.loads(execute("explain (analyze,format json) "+query))[0]["Plan"]["Plans"][0]
        assert plan["Index Name"]==index and plan["Actual Rows"]<=1 and not plan.get("Rows Removed by Filter"),plan
        print("PASS",index,plan["Actual Rows"],"rows")
    from capacity import login
    session=login(base)
    # 锁住单条查询使用的表，不接触用户工作区。主池为 4，普通名额 2，单项目 1。
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=env) as lock:
        lock.stdin.write("begin; lock table decision_log in access exclusive mode; select 1;\n")
        lock.stdin.flush()
        assert lock.stdout.readline().strip()=="1"
        with ThreadPoolExecutor(1) as workers:
            first=workers.submit(admin,"/governance/flow")
            try:
                check.wait(lambda:execute("select count(*) from pg_stat_activity where wait_event_type='Lock' and query like '%decision_log%'")=="1")
                admin("/governance/flow",status=429)
                with check.call(base+"/admin/v1/projects/2/ops/billing",headers=session,status=429,raw=True) as rejected:
                    assert rejected.headers.get("Retry-After")=="1"
                assert "policy" in admin("/pulse") and "settings" in admin("/fleet",2)
            finally:
                lock.stdin.write("rollback;\n")
                lock.stdin.close()
            assert first.result()==[]
    assert admin("/governance/flow")==[]
    assert check.call(base+"/admin/v1/projects/2/ops/billing",headers=session)["invoices"]==[]
    metrics=check.call(base+"/actuator/prometheus",raw=True).read()
    assert b"nexus_admin_read_rejected_total" in metrics and b"nexus_mapper_slow_seconds_count" in metrics and b"GovernanceMapper.flow" in metrics
    print("PASS project overload, heartbeat, slow mapper, recovery")
    # 两个项目同时争抢各自分钟配额，单项目热点不能消耗另一个项目的额度。
    import uuid,threading
    execute("update fleet set rpm=4,strict=true,parallel=4 where project in (1,2)")
    generations={p:int(execute(f"select generation from fleet where project={p}")) for p in (1,2)}
    barrier=threading.Barrier(16)
    def reserve(p):
        event=dict(project=p,generation=generations[p],id=str(uuid.uuid4()),budget=16,revision=1,output=1)
        barrier.wait(timeout=10)
        url=base+"/internal/v1/reserve"
        try:
            check.call(url,event,budget.HEADERS)
            return p
        except AssertionError as failure:
            if failure.args[0]!=(url,429,200):raise
            return 0
    with ThreadPoolExecutor(16) as workers:
        results=list(workers.map(reserve,[1,2]*8))
    assert results.count(1)==results.count(2)==4 and results.count(0)==8,results
    print("PASS 16 concurrent reservations, 4 grants per project, 8 rejected")
    # 不经应用写入时也应失效，回滚不应改变版本。
    epoch="select token from snapshot_epoch where scope='ROUTE'"
    before=execute(epoch)
    execute("begin; update fleet set rpm=rpm+1 where project=1;rollback")
    assert execute(epoch)==before
    execute("update fleet set rpm=rpm+1 where project=1")
    assert execute(epoch)!=before
    execute("""insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace,created)
        select gen_random_uuid(),p,'A','mock','test','a','fixed','generation',0,5,1,1,200,'test',d
        from generate_series(1,2)p cross join (values ('2025-01-31 23:59:59Z'::timestamptz),('2025-02-01 00:00:00Z'))t(d);
        insert into reservation(id,project,started,budget,held_usd) values(gen_random_uuid(),1,'2025-01-15Z',128,0.01)""")
    def archive(month,apply=True,success=True):
        result=subprocess.run(cmd+["-v","month="+month,"-v","project=1","-v","apply="+str(apply).lower(),"-f","scripts/history.sql"],
            env=env,text=True,capture_output=True)
        assert (result.returncode==0)==success,(result.stdout,result.stderr)
        return result.stdout
    assert "2|0|2|1" in archive("2025-01",False)
    archive("2025-01",success=False)
    assert execute("select count(*) from history_cold")=="0"
    execute("""insert into api_key(id,project,digest,label,expires) values(gen_random_uuid(),1,repeat('a',64),'test',now()+interval '1 day');
        insert into usage_record(id,project,key_id,revision,outcome,created)
        select r.id,1,k.id,1,'FAILED',r.started from reservation r join api_key k on k.project=r.project where r.held_usd is not null;
        insert into charge_review(project,id,usd,digest,actor,note)
        select project,id,0.007,repeat('a',64),'admin','test' from reservation where held_usd is not null""")
    # 时间戳完全相同，跨页必须按 ID 有序且无遗漏。真实 Mapper 与明细基准逐项比对。
    import urllib.parse
    execute("""insert into usage_record(id,project,key_id,revision,outcome,created,first_ms)
       select gen_random_uuid(),1,k.id,1,'FAILED','2025-01-07 12:13:14.123456Z',n
       from api_key k cross join generate_series(1,3200)n where k.project=1;
       analyze usage_record; select refresh_usage_days()""")
    assert execute("select count(*) from usage_drift")=="0"
    first=admin("?view=USAGE&page=149")
    assert not first["models"] and not first["keys"] and first["totals"]["requests"]==3201
    previous=first["usage"][-1]
    params=urllib.parse.urlencode(dict(view="USAGE",micros=int(previous["cursor_us"]),after=previous["id"]))
    # 验证并列时间戳可直接定位后继编号，不能用顺序扫描代替。
    query="""select id from usage_record where project=1 and created='2025-01-07 12:13:14.123456Z'
      and id>'%s'::uuid order by id limit 20"""%previous["id"]
    plan=json.loads(execute("explain (analyze,format json) "+query))[0]["Plan"]["Plans"][0]
    assert plan["Index Name"]=="usage_seek" and plan.get("Rows Removed by Filter",0)==0,plan
    seek=admin("?"+params)
    assert seek["usage"]==admin("?page=150")["usage"] and len(seek["usage"])==20
    assert not admin("?view=KEYS")["usage"] and len(admin("?view=HOME")["usage"])==5
    admin("?view=USAGE&micros=12",status=400)
    # 审核旧单、删除和重新汇总必须立刻可见。
    assert seek["totals"]["estimated_usd"]==0.007
    execute("update charge_review set usd=0.008")
    assert admin("?view=HOME")["totals"]["estimated_usd"]==0.008
    execute("update charge_review set usd=0.007;delete from usage_record where first_ms is not null;select refresh_usage_days()")
    assert execute("select count(*) from usage_drift")=="0" and admin("")["totals"]["requests"]==1
    print("PASS project views, 3200 timestamp ties, cursor page 151, review, deletion and rollup")
    for _ in range(2):
        assert "2|2|0|0" in archive("2025-01")
    assert "1|1|0|0" in archive("2025-02")
    assert execute("select count(distinct tableoid),sum((detail->>'estimated_usd')::numeric)=0.007,max(project) from history_cold")=="2|t|1"
    execute("update decision_log set duration=10 where project=1")
    archive("2025-01",success=False)
    assert execute("select count(*) from history_cold where detail->>'duration'='5'")=="2"
    assert execute("select count(*) from decision_log")=="4"
    print("PASS rollback, UTC partition, unresolved, replay, drift and source retention")

def check_pending(base,private):
    """在回执回放的独立账本模拟迟到、跨项目、金额冲突与分组待核。"""
    import json,sys
    from pathlib import Path
    sys.path.insert(0,str(Path("scripts").resolve()))
    from billing import preview_sql
    budget.verify(base)
    port,password=private
    sql=shutil.which("psql") or "/opt/homebrew/opt/libpq/bin/psql"
    def execute(statement):
        return subprocess.check_output([sql,"-XAtq","-v","ON_ERROR_STOP=1","-h","127.0.0.1","-p",str(port),"-U","nexus","postgres"],
            input=statement,env={"PGPASSWORD":password},text=True).strip()
    # 同一向量日报每分钟重放时，不应制造新行版本。数值变化仍须同步。
    def snapshot(tokens):
        rows=dict(rows=[],vectors=[dict(project=1,billed="2025-10-01",tokens=tokens,unresolved=0)])
        execute(Path("scripts/billing.sql").read_text().replace("-- load",json.dumps(rows).encode().hex()))
        return execute("select xmin,tokens from embedding_day where project=1 and billed='2025-10-01'")
    original=snapshot(21)
    assert original.endswith("|21") and original==snapshot(21)
    assert snapshot(22).endswith("|22")
    print("PASS unchanged embedding snapshot skips UPDATE")
    invoice=dict(project=1,day="2025-11-01",model="gpt-4.1-mini",kind="chat",usd="0.00001")
    def reason(**override):
        group,=[g for g in json.loads(execute(preview_sql([{**invoice,**override}])))["pending_groups"]
                if g["model"]==invoice["model"] and g["day"]==invoice["day"]]
        return group["reason"]
    execute("""update reservation set started='2025-11-01T00:00:00Z' where id in (select id from usage_record where outcome='UNKNOWN');
        update usage_record set created='2025-11-01T00:00:00Z' where outcome='UNKNOWN';""")
    assert reason()=="REQUEST_EVIDENCE"
    execute("update usage_record set outcome='FAILED' where outcome='UNKNOWN';")
    assert reason(project=2)==reason(kind="embedding")=="MISSING_INVOICE"
    assert reason(usd="0.2")=="OUT_OF_RANGE" and reason()=="SINGLE_REVIEW"
    assert execute("select count(*) from invoice_line;")=="0"
    def duplicate(count):
        execute(f"""create temporary table clone as select gen_random_uuid() id from generate_series(1,{count});
            insert into reservation select (jsonb_populate_record(null::reservation,to_jsonb(r)||to_jsonb(c))).*
              from (select * from reservation where id in (select id from usage_record where outcome='FAILED') order by id limit 1) r
              cross join clone c;
            insert into usage_record select (jsonb_populate_record(null::usage_record,to_jsonb(u)||to_jsonb(c))).*
              from (select * from usage_record where outcome='FAILED' order by id limit 1) u cross join clone c;""")
    duplicate(1)
    assert reason()=="GROUP_REVIEW"
    execute("""insert into invoice_line(project,billed,model,kind,usd,digest)
        values(1,'2025-11-01','gpt-4.1-mini','chat',0.00001,repeat('b',64));""")
    assert reason(usd="0")=="CONFLICT" and reason()=="GROUP_REVIEW"
    duplicate(198)
    assert reason()=="GROUP_REVIEW"
    duplicate(1)
    assert reason()=="GROUP_LIMIT"
    assert execute("select count(*) from charge_review;")=="0"
    print("PASS invoice coverage, unknown outcomes, single/group review, conflict, no writes")


if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):os.environ[name+"_PASSWORD"]=secrets.token_hex(22)
    os.environ.setdefault("NEXUS_TEST_PG_BIN",os.path.abspath(".local/private-pg/package/native/bin"))
    def start(fn,extra,private):
        def perf_check(base):fn(base,private)
        budget.run(perf_check,extra=extra or {"SPRING_DATASOURCE_HIKARI_MAXIMUM_POOL_SIZE":"4","JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2"},private=private)
    # 回执重投实验使用单独的临时数据库，不复用归档测试夹具或本机账本。
    private_database.run=start
    private_database.isolated(check_pending,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"})
    private_database.isolated(verify)
