"""临时数据库和独立控制面验证美元预留。无推理网关与真实出站凭据。"""
import concurrent.futures
import os
import socket,shutil,tempfile
import subprocess
import threading
import time
import uuid
import check


TOKEN = uuid.uuid4().hex
HEADERS = {"X-Service": TOKEN}


def verify(BASE):
    check.admin = BASE + "/admin/v1/projects/"
    def admin(path="", body=None, status=200):
        return check.manage(path, body, status, p=1, user="admin")
    day=time.strftime("%Y-%m-%d",time.gmtime())
    path="/ledger?day="+day
    assert "diagnostics" in admin("/ops/incidents")
    assert "experiments" in admin("/ops/quality")
    check.manage("/ops/incidents",user="viewer",status=403)
    check.manage("/overview",user="viewer")
    check.manage("/ops/live",user="viewer")
    check.manage("/ops/live",user="viewer",p=1,status=403)
    check.manage("/ops/billing",user="viewer",status=403)
    check.manage("/ops/billing",user="finance")
    check.manage("/ops/billing",user="finance",p=1,status=403)
    check.manage("/ops/access",user="finance",status=403)
    check.manage("/overview",user="viewer",p=1,status=403)
    check.manage("/keys",{},user="viewer",status=403)
    check.manage(path,user="viewer",status=403)
    check.manage(path,user="finance",p=1,status=403)
    check.manage("/overview",user="finance",status=403)
    assert check.manage(path,user="finance")==[]
    model = admin("/models", dict(provider="openai", model="gpt-4.1-mini"))
    admin("/revisions", check.publish(model["id"], 1))
    key = admin("/keys", dict(label="预算验证", hours=1))
    rule = admin("/fleet")["settings"]
    admin("/fleet", dict(rule, daily_usd=-1), 400)
    admin("/fleet", dict(rule, daily_usd=0.00000001), 400)
    rule = admin("/fleet", dict(rule, daily_usd=0.0000600))
    assert not rule["strict"]
    # 无评测时不能解除观察。无法解析或缺失开关也不能隐式开启换模。
    policy=admin("/platform")["policy"]
    assert not policy["ready"] and policy["shadow"]
    admin("/platform/policy",dict(policy,shadow=False,run=str(uuid.uuid4())),409)
    admin("/platform/policy",dict(policy,shadow=None),400)
    admin("/platform/policy",policy)
    prompt=dict(body="第一版",version=0,percent=100)
    admin("/platform/prompt",dict(prompt,percent=20),409)
    admin("/platform/prompt",prompt)
    admin("/platform/prompt",prompt,409)
    admin("/platform/prompt",dict(prompt,body="灰度",version=1,percent=20))
    admin("/platform/prompt",dict(prompt,version=2,percent=20),409)
    admin("/platform/prompt",dict(prompt,version=2))
    assert [x["body"] for x in admin("/platform")["prompts"]]==["第一版","灰度","第一版"]
    # (100 输入 * 0.4 + 10 输出 * 1.6) / 百万 = 0.000056 美元。
    def hold():
        return dict(id=str(uuid.uuid4()), project=1, revision=2, budget=110,
                    output=10, key=key["id"], generation=rule["generation"])
    reserve = BASE + "/internal/v1/reserve"
    usage = BASE + "/internal/v1/usage"
    early=hold()
    check.call(reserve,early,HEADERS)
    check.call(reserve,hold(),HEADERS,429)
    release=BASE+"/internal/v1/release-unused"
    check.call(release,dict(early,project=2),HEADERS,409)
    check.call(release,early,HEADERS)
    check.call(release,early,HEADERS,409)
    assert admin("/fleet")["settings"]["pending_calls"]==0
    cancel=BASE+"/internal/v1/cancel-reservation"
    late=hold()
    check.call(cancel,late,HEADERS)
    check.call(reserve,late,HEADERS,429)
    lost=hold()
    check.call(reserve,lost,HEADERS)
    check.call(cancel,dict(lost,project=2),HEADERS,409)
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _:check.call(cancel,lost,HEADERS),range(3)))
    assert admin("/fleet")["settings"]["pending_calls"]==0
    print("PASS cancellation before reserve, lost grant, repeated cancellation and scope")
    barrier = threading.Barrier(8)
    def contend(_):
        body = hold()
        barrier.wait(timeout=10)
        try:
            check.call(reserve, body, HEADERS)
            return body["id"]
        except AssertionError as error:
            if error.args[0] != (reserve, 429, 200):
                raise
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        winners = list(filter(None, pool.map(contend, range(8))))
    assert len(winners) == 1
    assert admin("/fleet")["settings"]["pending_usd"] == 0.000056
    check.call(release,dict(id=winners[0],project=1),HEADERS)
    # 放宽项目预算，单独验证密钥的并发抢占与未知费用。
    rule = admin("/fleet", dict(rule,daily_usd=1))
    admin("/platform/cap",dict(id=key["id"],previous=0,amount=0.0000600))
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        winners = list(filter(None, pool.map(contend, range(8))))
    assert len(winners) == 1
    event = dict(id=winners[0], project=1, revision=2, key=key["id"],
                 outcome="SUCCEEDED", input=10, cached=10, output=1, duration=15, first=10)
    # 在隔离数据库确认第一次入账后丢弃响应，模拟网关未收到确认而并发重投。
    import http.client,json,urllib.parse
    conn=http.client.HTTPConnection(urllib.parse.urlsplit(BASE).netloc,timeout=5)
    try:
        conn.request("POST","/internal/v1/usage",json.dumps(event),{**HEADERS,"Content-Type":"application/json"})
        check.wait(lambda:admin("/fleet")["settings"]["pending_calls"]==0)
    finally:
        conn.close()
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _:check.call(usage,event,HEADERS),range(3)))
    check.call(usage, dict(event, cached=0), HEADERS, 409)
    check.call(usage,dict(event,id=lost["id"]),HEADERS,409)
    for cached in [-1,11,0.5,"1"]:
        check.call(usage,dict(event,cached=cached),HEADERS,400)
    check.call(usage,dict(event,outcome=1),HEADERS,400)
    check.call(cancel,event,HEADERS,409)
    after = admin("/fleet")["settings"]
    assert after["settled_usd"] == 0.0000026 and after["pending_calls"] == 0
    rows=admin(path)
    assert len(rows)==1 and rows[0]["request_id"]==event["id"] and rows[0]["estimated_usd"]==0.0000026
    print("PASS lost receipt, three concurrent redeliveries, one charge, conflicting receipt rejected")
    unknown = hold()
    check.call(reserve, unknown, HEADERS)
    check.call(usage, dict(event, id=unknown["id"], outcome="UNKNOWN",
                           input=None, cached=None, output=None), HEADERS)
    check.call(reserve, hold(), HEADERS, 429)
    assert admin("/fleet")["settings"]["pending_usd"] == 0.000056
    assert check.manage("/fleet")["settings"]["pending_usd"] == 0
    other=admin("/keys",dict(label="独立密钥",hours=1))
    check.call(reserve,dict(hold(),key=other["id"]),HEADERS)
    print("8 contenders, one grant; cached settlement, replay, unknown and isolation OK")


def run(experiment=None,extra=None,private=None,*,control_jar="control/target/control-1.0-SNAPSHOT.jar",audit_log=None,heap_mib=192):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        PORT=sock.getsockname()[1]
    BASE=f"http://127.0.0.1:{PORT}"
    db = "nexus_budget_" + uuid.uuid4().hex
    docker = ["docker", "compose", "exec", "-T", "db"]
    env = {k: os.environ[k] for k in ("PATH","HOME","DB_PASSWORD","ADMIN_PASSWORD","TEAM_PASSWORD")}
    for role in ("VIEWER","FINANCE"):
        env[role+"_PASSWORD"]=os.environ[role+"_PASSWORD"]=uuid.uuid4().hex
    env.update(CONTROL_SERVICE_TOKEN=TOKEN, NEXUS_PROVIDER="openai")
    if extra:env.update(extra)
    port=19432
    if private:
        assert experiment
        port,env["DB_PASSWORD"]=private
        db="postgres"
    else:subprocess.run(docker+["createdb","-U","nexus",db], check=True)
    # JVM 会延迟加载依赖，长压测不能引用下一次打包将覆盖的文件。
    snapshot=tempfile.TemporaryDirectory()
    try:
        jar=shutil.copyfile(control_jar,snapshot.name+"/control.jar")
        # 仅授权对照需要在运行中读取控制面输出，普通测试随临时包一起清理。
        with open(audit_log or os.path.join(snapshot.name,"control.log"),"x") as log:
            assert heap_mib in (192,256)
            service = subprocess.Popen(["java",f"-Xmx{heap_mib}m","-jar",jar,
                f"--server.port={PORT}",f"--spring.datasource.url=jdbc:postgresql://127.0.0.1:{port}/{db}"],
                env=env, stdout=log, stderr=log)
        try:
            for _ in range(450):
                if service.poll() is not None:
                    raise RuntimeError("临时控制面启动失败，退出码 %s" % service.returncode)
                try:
                    check.call(BASE+"/actuator/health")
                    break
                except OSError:
                    time.sleep(.2)
            else:
                raise TimeoutError("临时控制面未就绪")
            if experiment:return experiment(BASE)
            verify(BASE)
            from tenancy import verify_tenants
            verify_tenants(BASE)
            # 只向隔离账本写入边界金额，验证重复导入、冲突回滚以及跨项目查询。
            import json
            from pathlib import Path
            def invoice(amount):
                raw=json.dumps(dict(rows=[dict(project=2,day="2026-01-01",model="gpt-4.1",kind="chat",currency="USD",usd=amount)],vectors=[],source="0"*64))
                sql=Path("scripts/billing.sql").read_text().replace("-- load",raw.encode().hex())
                return subprocess.run(docker+["psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],input=sql.encode(),capture_output=True)
            for _ in range(2):
                assert invoice("0.000001234").returncode==0
            assert invoice("1").returncode!=0
            values=check.manage("/ops/billing",user="finance")["invoices"]
            assert len(values)==1 and values[0]["usd"]==0.000001234 and values[0]["status"]=="INCOMPLETE"
            print("invoice duplicate, missing usage and conflicting amount OK")
            # 跨年周、超过旧明细上限的同一天、正负差额抵消，均需保留异常。
            sql="""insert into invoice_line(project,billed,model,kind,usd,digest)
                select 2,date '2025-12-31','m'||lpad(i::text,3,'0'),'chat',0.01,repeat('a',64)
                from generate_series(1,211)i;
                insert into embedding_day(project,billed,model,tokens,unresolved) values
                (2,'2025-12-01','a',100,0),(2,'2025-12-01','b',100,0);
                insert into invoice_line(project,billed,model,kind,usd,digest) values
                (2,'2025-12-01','a','embedding',0.000003,repeat('a',64)),
                (2,'2025-12-01','b','embedding',0.000001,repeat('a',64));"""
            subprocess.run(docker+["psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],input=sql.encode(),check=True)
            summary=check.manage("/ops/billing",user="finance")
            assert len(summary["invoices"])==200
            periods={(r["span"],r["billed"]):r for r in summary["periods"]}
            week=periods["week","2025-12-29"]
            assert week["lines"]==212 and week["incomplete"]==212 and week["usd"]==2.110001234 and week.get("delta") is None
            day=periods["day","2025-12-01"]
            assert day["delta"]==0 and day["differences"]==day["exceptions"]==2
            assert periods["month","2025-12-01"]["lines"]==213
            path="/ops/billing/lines?span=week&start=2025-12-29"
            check.manage(path,user="viewer",status=403)
            check.manage(path,user="team",status=403)
            check.manage(path,user="finance",p=1,status=403)
            for bad in (path+"&page=0",path+"&filter=BAD",path.replace("29","30"),path.replace("week","month")):
                check.manage(bad,user="finance",status=400)
            found=[]
            for page in range(1,28):
                part=check.manage(path+"&filter=EXCEPTION&page="+str(page),user="finance")
                assert part["more"]==(page<27)
                found.extend(r["model"] for r in part["rows"])
            assert len(found)==len(set(found))==212
            assert not check.manage(path+"&filter=DIFFERENCE",user="finance")["rows"]
            import sys
            sys.path.insert(0,str(Path("scripts").resolve()))
            from billing import preview_sql
            rows=[dict(project=2,day="2025-12-31",model=name,kind="chat",currency="USD",usd=amount)
                  for name,amount in [("m001","0.01"),("m002","0.011"),("unseen","0")]]
            result=subprocess.run(docker+["psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],
                input=preview_sql(rows).encode(),check=True,capture_output=True)
            report=json.loads(result.stdout)
            assert report["new"]==report["unchanged"]==report["conflicts"]==1
            assert check.manage("/ops/billing",user="finance")["periods"]==summary["periods"]
            print("read-only preview, full periods, cross-year, offsetting differences, paging and access OK")
            # 仅隔离实验库构造已结束账期，覆盖未知转待核、越权、金额冲突及并发审批。
            sql="""update reservation set started='2025-11-10' where id in (select id from usage_record where outcome='UNKNOWN');
            update usage_record set outcome='FAILED',created='2025-11-10' where outcome='UNKNOWN';
            insert into invoice_line(project,billed,model,kind,usd,digest)
              select project,billed,model,'chat',0.00001,repeat('d',64) from spend_line where outcome='FAILED';
            insert into answer_review(project,id,question,rubric,answer,judge_a,judge_b)
              select 1,id,'公开题','依据','候选',1,2 from usage_record where outcome='SUCCEEDED' limit 1;
            insert into embedding_day(project,billed,model,tokens,unresolved)
              select 1,(now() at time zone 'UTC')::date-i,'embed',1000-i*10,0 from generate_series(1,10)i;"""
            subprocess.run(docker+["psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],input=sql.encode(),check=True)
            data=check.manage("/ops/billing",p=1,user="admin")
            assert data["forecast"]["tomorrow"]>data["forecast"]["mean"]>0
            line=next(r for r in data["pending"] if r["outcome"]=="FAILED")
            assert line["proposed"]==0.00001
            charge=dict(digest=line["digest"],usd=line["proposed"],note="隔离账单核验")
            endpoint="/ops/review/charge/"+line["id"]
            check.manage(endpoint,dict(charge,usd=0),409,p=1,user="admin")
            check.manage(endpoint,charge,409,p=2,user="admin")
            check.manage(endpoint,charge,403,p=1,user="team")
            def submit(_):
                try:check.manage(endpoint,charge,p=1,user="admin");return 1
                except AssertionError as e:
                    if e.args[0][1]!=409:raise
                    return 0
            with concurrent.futures.ThreadPoolExecutor(3) as pool:assert sum(pool.map(submit,range(3)))==1
            assert check.manage("/ops/billing",p=1,user="admin")["accepted"][0]["usd"]==0.00001
            assert check.manage("/ledger?day=2025-11-10",p=1,user="admin")[0]["estimated_usd"]==0.00001
            sql=f"""create temp table cloned as select gen_random_uuid() id from generate_series(1,2);
            insert into reservation select (jsonb_populate_record(null::reservation,to_jsonb(r)||jsonb_build_object('id',c.id,'started','2025-11-09'))).*
              from reservation r cross join cloned c where r.id='{line["id"]}';
            insert into usage_record select (jsonb_populate_record(null::usage_record,to_jsonb(u)||jsonb_build_object('id',c.id,'created','2025-11-09'))).*
              from usage_record u cross join cloned c where u.id='{line["id"]}';
            insert into invoice_line(project,billed,model,kind,usd,digest)
              select distinct project,billed,model,'chat',0.00001,repeat('e',64) from spend_line where billed='2025-11-09';"""
            subprocess.run(docker+["psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],input=sql.encode(),check=True)
            def lab(path="",body=None,status=200):return check.manage("/ops/"+(path or "lab"),body,status,p=1,user="admin")
            count_before=check.manage("/fleet",p=1,user="admin")["settings"]["unresolved"]
            g=lab()["groups"][0]
            items=[dict(id=x["id"],usd="0.000005") for x in json.loads(g["entries"])]
            charge=dict(items=items,note="隔离逐笔凭证",digest=g["digest"])
            endpoint="/ops/allocate"
            lab("allocate",dict(charge,items=items*2),400)
            lab("allocate",dict(charge,items=[dict(x,usd=0) for x in items]),409)
            check.manage(endpoint,charge,409,p=2,user="admin")
            with concurrent.futures.ThreadPoolExecutor(3) as pool:assert sum(pool.map(submit,range(3)))==1
            assert not lab()["groups"]
            assert check.manage("/fleet",p=1,user="admin")["settings"]["unresolved"]==count_before-2
            assert sum(r["estimated_usd"] for r in check.manage("/ledger?day=2025-11-09",p=1,user="admin"))==0.00001
            lab("exam",dict(action="save",question="test",expected="broken"),400)
            lab("exam",dict(action="save",question="test",expected="1"))
            lab("exam",dict(action="run"))
            lab("exam",dict(action="run"),409)
            lab("exam",dict(action="retire",id=lab()["questions"][0]["id"]))
            assert lab()["jobs"][0]["extra"]==1 and not lab()["questions"]
            print("group approval, ledger, concurrent duplicate, frozen exam OK")
            review=check.manage("/ops/quality",p=1,user="admin")["review"][0]
            assert review["judge_a"] is None and review["disputed"]
            endpoint="/ops/review/answer/"+review["id"]
            check.manage(endpoint,dict(score=3,note="test"),400,p=1,user="admin")
            check.manage(endpoint,dict(score=1,note="test"),p=1,user="admin")
            check.manage(endpoint,dict(score=2,note="test"),409,p=1,user="admin")
            assert check.manage("/ops/quality",p=1,user="admin")["review"][0]["judge_a"]==1
            print("forecast, concurrent charge review, blind grading and duplicate guards OK")
            rid=str(uuid.uuid4())
            event=str(uuid.uuid4())
            sql=f"""insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace,similarity)
                values('{rid}',1,'A','gpt-4.1','测试','gpt-4.1','fixed','pgvector',0,1,1,0,200,'',0.98);
                insert into incident(id,project,rule,stage,actor) values('{event}',1,'offline','ACK','admin');"""
            subprocess.run(docker+["psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],input=sql.encode(),check=True)
            for endpoint,body in [("/ops/reject/"+rid,{}),("/ops/incident",dict(id=event,resolution="恢复验证"))]:
                check.manage(endpoint,body,409,p=2,user="admin")
                check.manage(endpoint,body,p=1,user="admin")
                check.manage(endpoint,body,409,p=1,user="admin")
            assert check.manage("/ops/live",p=1,user="admin")["matches"][0]["rejected_by"]=="admin"
            assert check.manage("/ops/incidents",p=1,user="admin")["incidents"][0]["stage"]=="CLOSED"
            print("cache rejection, incident closure, cross-project and duplicate guards OK")
        finally:
            service.terminate()
            service.wait(timeout=30)
    finally:
        snapshot.cleanup()
        if not private:subprocess.run(docker+["dropdb","-U","nexus",db], check=True)


if __name__ == "__main__":
    run()
