"""入口异常时保留独立的节点指标，不让历史值或缺失字段通过。"""
from pathlib import Path
import sys
import urllib.error
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import soak,soak_report
from datetime import datetime,timezone


def check_pools():
    timeout="hikaricp_connections_timeout_total"
    pending="hikaricp_connections_pending"
    a="127.0.0.1:19134"
    rows=[]
    for node in (a,"127.0.0.1:19135"):
        for key,value,pool in [("up",1,""),("nexus_relay_last_success_seconds",soak.time.time(),""),
                              (timeout,1 if node==a else 0,"main"),(pending,2,"main"),
                              (timeout,0,"pulse"),(pending,1,"pulse")]:
            rows.append(dict(metric={"instance":node,"__name__":key,"pool":pool},value=[0,str(value)]))
    for ordered in (rows,rows[::-1]):
        issues=[]
        result=soak.control_health(ordered,issues)
        assert result[a][timeout]==1 and result[a][pending]==3
        assert result[a]["pools"]["pulse"][timeout]==0 and issues==[a+":pool_timeout"]
    rows[2]["value"][1]="0"
    issues=[]
    soak.control_health(rows,issues)
    assert not issues
    result=soak.control_health(rows+[{}],issues)
    assert issues==["controls:invalid_metric"] and result[a][pending]==3
    rows[2]["value"][1]="NaN"
    rows.pop(5)
    issues=[]
    soak.control_health(rows+[rows[3]],issues)
    assert set(issues)=={a+":"+key for key in ("pool_missing","timeout_metric_missing","invalid_metric","duplicate_metric")}


def exercise():
    check_pools()
    data = {"up":1,"nexus_workers_online":2,"nexus_policy":7,"nexus_budget_owner":0,
            "nexus_batch_queue_age_seconds":0,"nexus_usage_oldest_seconds":0}
    def query(url,timeout):
        if url.endswith("/ready"):
            raise urllib.error.HTTPError(url,503,"unavailable",{},None)
        values={"up":1} if "timestamp" in url else data
        rows=[dict(metric={"node":node,"__name__":key},value=[0,str(value)])
              for node in ("A","B") for key,value in values.items()]
        return {"data":{"result":rows}}
    diag={"ready":2}
    with patch.object(soak,"fetch",query):
        reports,ok=soak.docker_sample(diag)
        assert not ok and "ready" not in diag and "ready:http_503" in diag["issues"]
        assert all(x["workers_online"]==2 for x in reports.values())
        data.pop("nexus_budget_owner")
        soak.docker_sample(diag)
        assert "owner" in diag["issues"]
    data["nexus_budget_owner"]=0
    def dual(url,timeout):
        if url.endswith("/ready"):return 2
        if "hikaricp" not in url:return query(url,timeout)
        metrics={"up":1,"nexus_relay_last_success_seconds":soak.time.time(),
                 "hikaricp_connections_pending":0,"hikaricp_connections_timeout_total":1}
        return {"data":{"result":[dict(metric={"instance":"127.0.0.1:19134","__name__":key},
                                       value=[0,str(value)]) for key,value in metrics.items()]}}
    with patch.object(soak,"fetch",dual):
        assert not soak.docker_sample(diag,True)[1]
        assert "127.0.0.1:19134:pool_timeout" in diag["issues"]
        assert "127.0.0.1:19135:down" in diag["issues"]
        assert "127.0.0.1:19135:pool_timeout" not in diag["issues"]
        assert "127.0.0.1:19135:timeout_metric_missing" in diag["issues"]
    with patch.object(soak,"fetch",side_effect=TimeoutError):
        assert not soak.docker_sample(diag)[1]
        assert all(s+":TimeoutError" in diag["issues"] for s in ("ready","metrics","freshness"))
    rows=[dict(time=datetime.fromtimestamp(i,timezone.utc).isoformat(),ok=True,ready=2,
               controls={"a":{"up":1},"b":{"up":1}}) for i in range(0,86400,30)]
    assert soak_report.summarize(rows,86400)["passed"]
    assert not soak_report.summarize(rows[:2],60)["completed"]
    rows[10]["ready"]=1
    assert not soak_report.summarize(rows,86400)["passed"]
    rows.pop(10)
    assert soak_report.summarize(rows,86400)["gaps"]==1
    print("PASS readiness, retained evidence, missing owner, timeout")


if __name__=="__main__":
    exercise()
