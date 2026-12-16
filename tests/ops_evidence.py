"""只读执行实际 Mapper 查询，用 CTE 隔离时间边界和跨项目同号样本。"""
import json
import subprocess
import xml.etree.ElementTree as ET

mapper = ET.parse("control/src/main/resources/mapper/GovernanceMapper.xml")
fixtures = """
with project(id) as (values (1),(2)),
decision_log(id,project,status,duration,source,quarantined,rejected_by,saved,created,node,policy,reason,trace) as (
 values
 (1,1,200,30,'pgvector',false,null,1000000,now(),'A',3,'fixed',''),
 (2,2,429,10,'rejected',false,null,0,now(),'B',4,'fixed',''),
 (3,1,503,100,'rejected',true,null,0,now(),'A',3,'fixed',''),
 (4,1,200,1400,'generation',false,null,0,now()-interval '16 minutes','B',3,'fixed',''),
 (5,1,502,20,'rejected',false,null,0,now()-interval '25 hours','B',2,'fixed','')
),
usage_record(id,project,trace_id,upstream_status,queue_ms,admission_ms,header_ms) as (
 values (3,2,'foreign',500,0,0,0),(3,1,'local',429,0,0,0),(4,1,'slow',200,900,0,0)
),
audit(project,action,created,version) as (
 values (2,'foreign',now(),6),(1,'future',now()+interval '1 minute',5),
 (1,'local',now()-interval '2 minutes',3),(1,'old',now()-interval '22 minutes',1)
)
"""

def read(name):
    sql = mapper.find(f"select[@id='{name}']").text.replace("#{p}", "1")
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
    failed, slow = read("evidence")
    assert (failed["trace_id"],failed["action"],failed["signal"]) == ("local","local","upstream")
    assert slow["action"] is None and slow["signal"] == "queue"
    print("驾驶舱窗口、跨项目隔离、诊断优先级与变更时间边界通过")
