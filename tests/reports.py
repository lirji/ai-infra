"""验证公开报表接口的筛选、分页和权限。所有样本只进入短期数据库。"""
import os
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


def verify(base,db):
    check.admin=base+"/admin/v1/projects/"
    verify_live(db.sql)


if __name__=="__main__":
    for name in ("ADMIN","DB","TEAM"):
        os.environ[name+"_PASSWORD"]=secrets.token_hex(22)
    os.environ.setdefault("NEXUS_TEST_PG_BIN",str(Path(".local/private-pg/package/native/bin").resolve()))
    with temporary_database() as private:
        budget.run(lambda base:verify(base,Database(private)),private=private,
                   extra={"JAVA_TOOL_OPTIONS":"-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"})
