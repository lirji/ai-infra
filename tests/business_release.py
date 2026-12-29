"""真实控制面和独立 PostgreSQL，验证手工绕过、错误项目、旧报告和重放。"""
import os,sys,uuid,secrets,subprocess,time
from pathlib import Path
import check
from budget import run
from rollup import Database
from private_database import temporary_database
sys.path.insert(0,str(Path("scripts").resolve()))
from business_history import statement
from business_publish import evidence


def recovery(private):
    """仅在本次随机端口的临时库制作逻辑备份，恢复到第二个全新实例再检查门禁。"""
    opts=["-h","127.0.0.1","-U","nexus","-d","postgres","-p"]
    tools=Path(db.cmd[0]).parent
    snapshot_sql="""select (select count(*) from business_receipt),(select count(*) from business_review),
          (select count(*) from quality_case where source_review is not null),
          (select count(*) from usage_record), (select max(revision) from route_revision where project=1),
          (select ledger_fingerprint(true)),
          (select business_ready(project,baseline,deployment) from business_review where decision='REVIEW' limit 1)"""
    expected=db.sql(snapshot_sql)
    assert expected.startswith("10|") and "|1|10|3|" in expected
    archive=subprocess.check_output([str(tools/"pg_dump"),"-Fc",*opts,str(private[0])],env=db.env,timeout=90)
    start=time.monotonic()
    with temporary_database() as other:
        restored=Database(other)
        subprocess.run([str(tools/"pg_restore"),"--exit-on-error","--single-transaction",*opts,str(other[0])],
                       input=archive,env=restored.env,timeout=90,check=True)
        assert restored.sql(snapshot_sql)==expected
        seconds=round(time.monotonic()-start,2)
        # 原控制面进程已退出。在另一套独立 PostgreSQL 上拉起控制面，验证权限、发布水位和回执。
        def takeover(base):
            check.admin=base+"/admin/v1/projects/"
            check.manage("/business-reviews",p=1,user="viewer",status=403)
            reports=check.manage("/business-reviews",p=1,user="admin")
            approved=evidence(1,restored.sql)
            assert approved["revision"]==3
            assert any(item["run"]==approved["run"] and item["decision"]=="REVIEW" for item in reports)
            assert restored.sql(snapshot_sql)==expected
        run(takeover,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"},private=other)
        print("PASS isolated restore",len(archive),"bytes",seconds,"seconds, API",round(time.monotonic()-start,2),"seconds")


def verify(base,canary=False):
    check.admin=base+"/admin/v1/projects/"
    def admin(path,body=None,status=200):
        return check.manage(path,body,status,p=1,user="admin")
    check.manage("/business-reviews",p=1,user="viewer",status=403)
    assert admin("/business-reviews")==[]
    models=[admin("/models",dict(provider="openai",model=m))["id"] for m in ("gpt-4.1","gpt-4.1-mini")]
    admin("/revisions",check.publish(models[0],1))
    body=check.publish(models[1],2)
    probe="/release-readiness?deployment="+models[1]+"&expected=2"
    check.manage(probe,p=1,user="viewer",status=403)
    admin(probe.replace(models[1],str(uuid.uuid4())),status=404)
    assert not admin(probe)["eligibleForReview"]
    admin("/revisions",body,412)
    db.sql(statement(1,uuid.uuid4(),"SANDBOX",dict(cases=100)))
    admin("/revisions",body,412)
    receipts=[]
    targets={}
    metrics=dict(cases=5,calls=5,p95Ms=100,score=1)
    for p,side,model in [(1,"oracle","gpt-4.1"),(2,"candidate","gpt-4.1-mini")]:
        if p==2:
            db.sql("update deployment set provider='openai',model='gpt-4.1-mini' where id=(select deployment from route_revision where project=2 and revision=1)")
        rev=3-p
        deployment=db.sql(f"select deployment from route_revision where project={p} and revision={rev}").strip()
        targets[side]=dict(project=p,revision=rev,model=model,prompt=0,deployment=deployment)
        key=uuid.uuid4()
        db.sql(f"insert into api_key(id,project,digest,label,expires) values('{key}',{p},'{secrets.token_hex(32)}','test',now()+interval '1 hour')")
        for i in range(5):
            rid=str(uuid.uuid4())
            db.sql(f"""insert into usage_record(id,project,key_id,revision,outcome,created,input_tokens,output_tokens,cached_tokens,duration_ms,first_ms)
                values('{rid}',{p},'{key}',{rev},'SUCCEEDED',now(),12,10,0,90,10)""")
            db.sql(f"""insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace)
                values('{rid}',{p},'local','{model}','test','{model}','fixed','test',0,90,1,0,200,'test')""")
            receipts.append(dict(side=side,sample=str(i),request_id=rid))
    source=receipts[0]["request_id"]
    path="/ops/regression/"+source
    case=dict(kind="RETRIEVAL",expected='{"days":7}')
    db.sql(f"""insert into answer_review(project,id,question,rubric,answer,judge_a,judge_b)
              values(1,'{source}','公开退货题','天数','错误答案',0,1)""")
    admin(path,case,409)
    admin("/ops/review/answer/"+source,dict(score=1,note="缺失证据"))
    check.manage(path,case,status=403,p=1,user="viewer")
    admin(path,dict(case,expected="1 2"),400)
    admin(path,dict(case,kind="other"),400)
    admin(path,case)
    admin(path,dict(case,expected="0"),409)
    assert db.sql(f"select expected from quality_case where source_review='{source}'").strip()==case["expected"]
    summary=dict(knowledgeDigest="a"*64,contract="b"*64,artifactDigest="d"*64,observations=dict(oracle=metrics,candidate=metrics),targets=targets)
    def review(rows):
        return db.sql(statement(1,uuid.uuid4(),"REVIEW",summary,models[1],rows,2)).splitlines()[-1]
    assert review([])=="HOLD"
    portfolio=dict(profiles=7,agreement=1,mrr=1,suite=dict(version="a"*64,contract="b"*64,artifactDigest="d"*64,
        portfolio=dict(linked=4000,customer=150,rag=200,dialog=100,agent=150,sql=150,workflow=100,security=100,fault=100),quality=dict(cases=48,recall3=1),
        work=dict(reranks=12),checks=["tenant","auth","order","sql","write-blocked","agent-order",
        "session-isolated","legacy-tools","eval-gate","eval-empty-blocked","workflow-approval"]))
    db.sql(statement(1,uuid.uuid4(),"SANDBOX",portfolio))
    admin("/revisions",body,412)
    assert review(receipts)=="REVIEW"
    try:review(receipts)
    except subprocess.CalledProcessError:pass
    else:raise AssertionError("回执被重复使用")
    assert admin("/business-reviews")[0]["decision"]=="REVIEW"
    db.sql("update business_review set created=now()-interval '25 hours' where decision='REVIEW'")
    admin("/revisions",body,412)
    db.sql("update business_review set created=now() where decision='REVIEW'")
    db.sql(statement(1,uuid.uuid4(),"HOLD",dict(reason="REGRESSION"),models[1]))
    admin("/revisions",body,412)
    db.sql("delete from business_review where decision='HOLD'")
    db.sql(statement(1,uuid.uuid4(),"HOLD",dict(reason="PORTFOLIO")))
    admin("/revisions",body,412)
    db.sql(statement(1,uuid.uuid4(),"SANDBOX",portfolio))
    db.sql("update business_review set created=now()-interval '27 hours' where mode='SANDBOX'")
    admin("/revisions",body,412)
    db.sql(statement(1,uuid.uuid4(),"SANDBOX",portfolio))
    for change in (dict(artifactDigest="e"*64),dict(version="c"*64),dict(contract="c"*64),dict(portfolio={"rag":1050})):
        db.sql(statement(1,uuid.uuid4(),"SANDBOX",dict(portfolio,suite=dict(portfolio["suite"],**change))))
        admin("/revisions",body,412)
    db.sql(statement(1,uuid.uuid4(),"SANDBOX",portfolio))
    db.sql("insert into prompt_revision(project,version,body,percent,actor) values(2,1,'changed',100,'test')")
    assert not admin(probe)["eligibleForReview"]
    admin("/revisions",body,412)
    db.sql("delete from prompt_revision where project=2 and version=1")
    try:evidence(1,db.sql)
    except ValueError:pass
    else:raise AssertionError("尚未切换的路由不得发布应用")
    # 首次成功评测、错误参照号均不应使新口径获得准入。
    ref=uuid.uuid4()
    candidate=dict(portfolio,comparisonKey="a"*64,referenceStatus="UNBASELINED",reasons=[])
    candidate["suite"]=dict(portfolio["suite"],operations=dict(usdPerTask="1.00"),p95Ms=100,
                            quality=dict(portfolio["suite"]["quality"],mrr=1))
    db.sql(statement(1,ref,"SANDBOX",candidate))
    assert not admin(probe)["eligibleForReview"]
    candidate.update(referenceRun=str(uuid.uuid4()),referenceStatus="FROZEN",
                     reference=dict(usdPerTask="1.00",p95Ms=100,mrr=1,recall3=1))
    db.sql(statement(1,uuid.uuid4(),"SANDBOX",candidate))
    admin("/revisions",body,412)
    candidate.update(referenceRun=str(ref))
    db.sql(statement(1,uuid.uuid4(),"SANDBOX",candidate))
    assert admin(probe)["eligibleForReview"]
    if canary:
        assert admin("/revisions",dict(body,percent=10))["revision"]==3
        try:evidence(1,db.sql)
        except ValueError:pass
        else:raise AssertionError("灰度阶段不得发布应用")
        assert admin("/revisions",check.publish(models[1],3))["revision"]==4
        assert evidence(1,db.sql)["revision"]==4
        db.sql("delete from release_transition where project=1 and revision=3")
        try:evidence(1,db.sql)
        except ValueError:pass
        else:raise AssertionError("丢失中间修订不得发布应用")
        print("PASS canary to full release, missing transition denied")
        return
    assert admin("/revisions",body)["revision"]==3
    admin(probe,status=409)
    assert db.sql("select kind from release_transition where project=1 and revision=3")=="DIRECT"
    proof=evidence(1,db.sql)
    assert proof["revision"]==3 and proof["deployment"]==models[1]
    assert admin("/revisions",body)["revision"]==3
    admin("/revisions",check.publish(models[0],3),412)
    print("business release OK")


if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):
        os.environ[name+"_PASSWORD"]=secrets.token_hex(20)
    with temporary_database() as private:
        db=Database(private)
        run(verify,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"},private=private)
        recovery(private)
    with temporary_database() as private:
        db=Database(private)
        run(lambda base:verify(base,True),extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"},private=private)
