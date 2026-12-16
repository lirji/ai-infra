"""只读执行实际 Mapper 查询，用 CTE 隔离时间边界和跨项目同号样本。"""
import json
import subprocess
import xml.etree.ElementTree as ET

mapper = ET.parse("control/src/main/resources/mapper/GovernanceMapper.xml")
fixtures = """
with project(id) as (values (1),(2)),
log_rows(id,project,status,duration,source,quarantined,rejected_by,saved,created,node,policy,reason,trace) as (
 values
 (1,1,200,30,'pgvector',false,null,1000000,now(),'A',3,'fixed',''),
 (2,2,429,10,'rejected',false,null,0,now(),'B',4,'fixed',''),
 (3,1,503,100,'rejected',true,null,0,now(),'A',3,'fixed',''),
 (4,1,200,1400,'generation',false,null,0,now()-interval '16 minutes','B',3,'fixed',''),
 (5,1,502,20,'rejected',false,null,0,now()-interval '25 hours','B',2,'fixed','')
),
decision_log as (select *, 'demo' model,'definition' cache_task,10 embedding_tokens from log_rows),
usage_estimate(model,provider,estimated_usd,cached_tokens,created) as (
 values ('modelA','openai',0.1,1000,now()),('modelA','openai',null,2000,now()),
 ('modelA','mock',0.8,2000,now()),('modelA','openai',0.5,2000,now()-interval '24 hours'),
 ('modelB','openai',null,null,now())
),
openai_text_rate(model,input_usd,cached_usd) as (values ('modelA',2.00,0.50)),
spend_line(billed,estimated_usd,pending,started) as (
 values ((now() at time zone 'UTC')::date,0.25,null,now()),
 ((now() at time zone 'UTC')::date,null,0.02,now()),
 ((now() at time zone 'UTC')::date-1,0.1,null,now()-interval '24 hours'),
 ((now() at time zone 'UTC')::date-9,5,null,now()-interval '9 days')
),
usage_record as (select *,now() created,12 output_tokens,'SUCCEEDED' outcome from (values (3,2,'foreign',500,0,0,0),(3,1,'local',429,0,0,0),(4,1,'slow',200,900,0,0)) as samples(id,project,trace_id,upstream_status,queue_ms,admission_ms,header_ms)),
audit(project,action,created,version) as (
 values (2,'foreign',now(),6),(1,'future',now()+interval '1 minute',5),
 (1,'local',now()-interval '2 minutes',3),(1,'old',now()-interval '22 minutes',1)
)
"""

def read(name, minutes=1440):
    sql = mapper.find(f"select[@id='{name}']").text.replace("#{minutes}",str(minutes)).replace("#{p}", "1")
    if name=="previousCalls": sql="select * from ("+sql+") t(calls)"
    query = fixtures + "select row_to_json(result) from (" + sql + ") result"
    lines = subprocess.check_output([
        "docker","exec","nexus-openai-db-1","psql","-XAtq","-v","ON_ERROR_STOP=1",
        "-c","begin read only; " + query + "; rollback"
    ], timeout=10, text=True)
    return [json.loads(line) for line in lines.splitlines()]

if __name__ == "__main__":
    summary, = read("cockpit")
    assert (summary["projects"],summary["calls"],summary["p95"]) == (2,3,30)
    assert all(summary[k]==1 for k in ("errors","limited","hits","vectors","blocked"))
    assert summary["saved"] == .001
    assert (summary["recent_calls"],summary["recent_tokens"]) == (3,36)
    efficiency, = read("efficiency")
    assert (efficiency["classified"],efficiency["reused"],efficiency["embedding"]) == (4,1,.0000008)
    assert read("previousCalls")==[{"calls":1}] and read("previousCalls",15)==[{"calls":1}]
    short,=[x for x in read("traffic",15) if x["kind"]=="total"]
    assert (short["calls"],short["p50"],short["p99"])==(3,30,30)
    traffic = read("traffic")
    total, = [r for r in traffic if r["kind"] == "total"]
    assert (total["calls"],total["success"],total["errors"],total["hits"],total["p95"]) == (4,2,2,1,1400)
    for kind in ("model","reason","source","status","hour"):
        assert sum(r["calls"] for r in traffic if r["kind"] == kind) == 4
    priced,unpriced = read("discounts")
    assert (priced["calls"],priced["missing"],priced["tokens"],priced["usd"],priced["discount"])==(2,1,1000,.1,.0015)
    assert unpriced["discount"] is None and unpriced["missing"]==1
    rolling,today,yesterday = read("expenses")
    assert (rolling["day"],rolling["usd"],rolling["pending"],rolling["unresolved"]) == ("rolling",.25,.02,1)
    assert today["calls"] == 2 and yesterday["usd"] == .1
    failed, slow = read("evidence")
    assert (failed["trace_id"],failed["action"],failed["signal"]) == ("local","local","upstream")
    assert slow["action"] is None and slow["signal"] == "queue"
    print("驾驶舱窗口、跨项目隔离、诊断优先级与变更时间边界通过")
