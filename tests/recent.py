"""离线覆盖采集缺口、重置和滚动验收。"""
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from recent import delta,summarize
import accept


def series(name,value=0):
    return dict(metric={"__name__":name},values=[[t,str(value)] for t in range(5,3601,5)])


rows=[series("up",1),series("process_start_time_seconds",1),series("process_cpu_usage",0.05),
      series("scrape_duration_seconds",0.03),series("nexus_identity_rejected_total",0),
      series("nexus_identity_queue_timeouts_total",0)]
assert summarize(rows,3600,True)["status"]=="ok"
assert delta([21,25,1,4])==8
late=series("nexus_auth_failures_total",1)
late["values"]=late["values"][-3:]
assert summarize([late,*rows],3600,True)["events"]["auth_failures"]==1
rows[-1]["values"][-1][1]="1"
assert summarize(rows,3600,True)["status"]=="review"
rows[0]["values"][55][1]="0"
rows[3]["values"][55][1]="5"
event=summarize(rows,3600,True)
assert event["failed"]==event["slow_or_failed"]==1 and event["recent_slow"][0]["peaks"]["scrape_ms"]==5000
rows[1]["values"][-1][1]="5"
assert summarize(rows,3600,True)["restarts"]==1
rows[0]["values"].pop(123)
assert summarize(rows,3600,True)["max_gap_s"]==10
assert summarize([],3600,True)["status"]=="incomplete"
assert summarize(rows[:-1],3600,True)["status"]=="incomplete"
metrics=[]
for port in (19134,19135):
    for task in ("usage","ledger","backlog"):
        for name,value in (("nexus_maintenance_last_success_seconds",3595),("nexus_summary_pending_days",0),
                           ("nexus_summary_oldest_seconds",0)):
            if task=="backlog" and value==0:continue
            metrics.append(dict(metric={"instance":f"127.0.0.1:{port}","task":task,"__name__":name},values=[[3599,str(value)]]))
with patch.object(accept.time,"time",return_value=3600),patch.object(accept,"read_local",return_value=dict(status="success",data={"result":metrics})):
    assert accept.summary(False) and not accept.summary(True)
    metrics[1]["values"][0][1]="1"
    assert not accept.summary(False)
    metrics[1]["values"][0][1]="0"
    metrics.pop()
    assert not accept.summary(False)
latencies={k:20 for k in ("native_ready","native_pulse","docker_ready","docker_pulse")}
report=dict(ok=True,rounds=10,gaps=0,success_p95_ms=latencies)
assert accept.cutover.performance(report)
for changes in (dict(rounds=9),dict(gaps=1),dict(ok=False),dict(success_p95_ms={})):
    assert not accept.cutover.performance(dict(report,**changes))
latencies["docker_ready"]=1001
assert not accept.cutover.performance(report)
print("PASS historical gaps, restart, counters, slow scrapes, missing peer and acceptance gates")
