"""真实控制面和独立 PostgreSQL，验证手工绕过、错误项目、旧报告和重放。"""
import os,sys,uuid,secrets,subprocess
from pathlib import Path
import check
from budget import run
from rollup import Database
from private_database import temporary_database
sys.path.insert(0,str(Path("scripts").resolve()))
from business_history import statement


def verify(base):
    check.admin=base+"/admin/v1/projects/"
    def admin(path,body=None,status=200):
        return check.manage(path,body,status,p=1,user="admin")
    check.manage("/business-reviews",p=1,user="viewer",status=403)
    assert admin("/business-reviews")==[]
    models=[admin("/models",dict(provider="openai",model=m))["id"] for m in ("gpt-4.1","gpt-4.1-mini")]
    admin("/revisions",check.publish(models[0],1))
    body=check.publish(models[1],2)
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
        targets[side]=dict(project=p,revision=rev,model=model)
        key=uuid.uuid4()
        db.sql(f"insert into api_key(id,project,digest,label,expires) values('{key}',{p},'{secrets.token_hex(32)}','test',now()+interval '1 hour')")
        for i in range(5):
            rid=str(uuid.uuid4())
            db.sql(f"""insert into usage_record(id,project,key_id,revision,outcome,created,input_tokens,output_tokens,cached_tokens,duration_ms,first_ms)
                values('{rid}',{p},'{key}',{rev},'SUCCEEDED',now(),12,10,0,90,10)""")
            db.sql(f"""insert into decision_log(id,project,node,model,category,proposed,reason,source,saved,duration,policy,prompt,status,trace)
                values('{rid}',{p},'local','{model}','test','{model}','fixed','test',0,90,1,0,200,'test')""")
            receipts.append(dict(side=side,sample=str(i),request_id=rid))
    summary=dict(knowledgeDigest="a"*64,contract="b"*64,observations=dict(oracle=metrics,candidate=metrics),targets=targets)
    def review(rows):
        return db.sql(statement(1,uuid.uuid4(),"REVIEW",summary,models[1],rows,2)).splitlines()[-1]
    assert review([])=="HOLD"
    portfolio=dict(profiles=7,agreement=1,mrr=1,suite=dict(version="a"*64,contract="b"*64,
        portfolio=dict(customer=150,rag=200,dialog=100,agent=150,sql=150,workflow=100,security=100,fault=100),quality=dict(cases=48,recall3=1),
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
    for change in (dict(version="c"*64),dict(contract="c"*64),dict(portfolio={"rag":1050})):
        db.sql(statement(1,uuid.uuid4(),"SANDBOX",dict(portfolio,suite=dict(portfolio["suite"],**change))))
        admin("/revisions",body,412)
    db.sql(statement(1,uuid.uuid4(),"SANDBOX",portfolio))
    db.sql("insert into prompt_revision(project,version,body,percent,actor) values(2,1,'changed',100,'test')")
    admin("/revisions",body,412)
    db.sql("delete from prompt_revision where project=2 and version=1")
    assert admin("/revisions",body)["revision"]==3
    assert admin("/revisions",body)["revision"]==3
    admin("/revisions",check.publish(models[0],3),412)
    print("business release OK")


if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):
        os.environ[name+"_PASSWORD"]=secrets.token_hex(20)
    with temporary_database() as private:
        db=Database(private)
        run(verify,extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"},private=private)
