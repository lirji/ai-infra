"""只读验证 Docker 入口、监控、项目隔离与用量，不发起模型生成。"""
import base64,os,statistics,time,urllib.parse
import check
check.admin="http://127.0.0.1:19204/admin/v1/projects/"
def admin(path=""):
    return check.manage(path,p=1,user="admin")
def prom(path):
    return check.call("http://127.0.0.1:19205/api/v1/"+path)["data"]
def verify():
    casdoor=check.call("http://127.0.0.1:19204/admin/v1/sso").get("primary")=="casdoor"
    denied=401 if casdoor else 403
    project=admin()
    assert project["live"] and project["enabled"]=="openai" and project["history"][0]["provider"]=="openai"
    assert project["policy"]["version"]==project["policy"]["ack"]
    print("OpenAI",project["history"][0]["model"],"policy",project["policy"]["version"])
    check.manage("/governance/profiles",p=1,status=denied)
    assert check.call("http://127.0.0.1:19220/ready")==2
    check.call("http://127.0.0.1:19220/v1/models",status=401)
    check.call("http://127.0.0.1:19220/internal/v1/snapshots/current",status=404,raw=True)
    check.call(check.admin+"1/pulse",status=401)
    pulse=admin("/pulse")
    assert pulse["policy"]["version"]==project["policy"]["version"]
    print("billingActive",pulse["billingActive"])
    check.manage("/runtime-health",p=2,user="team",status=denied)
    check.manage("/pulse",p=1,user="team",status=denied)
    if casdoor:check.manage("/pulse",p=2,user="team",status=401)
    else:assert set(check.manage("/pulse",p=2,user="team")["policy"])=={"version","ack","seen"}
    for area in ("cockpit","diagnosis","trends","settings","capacity","releases","sessions","database","flow"):
        check.manage("/governance/"+area,p=2,user="team",status=denied)
    check.manage("/patrol",p=2,user="team",status=denied)
    patrol=admin("/patrol")
    assert len(patrol["samples"])==240 and set(patrol["samples"])<={-1,0,1,2}
    assert patrol["step"]==15 and any(s>=0 for s in patrol["samples"])
    cap=admin("/governance/capacity")["usage"]
    assert cap["calls"]>=cap["timed"]>=0 and 0<=cap["occupied"]<=1440
    assert admin("/governance/settings")["limits"]["project"]==1
    versions=admin("/governance/releases")["versions"]
    assert versions[0]["revision"]==project["history"][0]["revision"]
    assert all(r["calls"]>=r["succeeded"]+r["failed"] for r in versions)
    summary=admin("/governance/cockpit")
    assert 0<=summary["vectors"]<=summary["hits"]<=summary["calls"]
    assert summary["errors"]+summary["limited"]<=summary["calls"]
    assert 0 <= summary["recent_calls"] <= summary["calls"] and summary["recent_tokens"] >= 0
    trends=admin("/governance/trends")
    assert trends["previous"]>=0
    assert len(admin("/governance/flow"))<=8
    assert not any({"subject","fingerprint","binding"} & row.keys() for row in admin("/governance/sessions"))
    assert not any("query" in row for row in admin("/governance/database")["slow"])
    for row in trends["discounts"]:
        assert 0<=row["missing"]<=row["calls"] and (row["discount"] or 0)>=0
    efficiency=trends["efficiency"]
    assert 0<=efficiency["reused"]<=efficiency["classified"]<=efficiency["calls"]
    total,=[r["calls"] for r in trends["traffic"] if r["kind"]=="total"]
    for kind in ("hour","model","reason","source","status"):
        assert sum(r["calls"] for r in trends["traffic"] if r["kind"]==kind)==total
    assert all(0<=r["unresolved"]<=r["calls"] for r in trends["expenses"])
    evidence=admin("/governance/diagnosis")["evidence"]
    assert len(evidence)<=20 and all(e["status"]>=400 or e["duration"]>=1000 for e in evidence)
    runtime=admin("/runtime-health")
    assert set(runtime["database"])=={"active","blocked","slow","idle_tx"}
    assert set(runtime["nodes"])=={"网关 A","网关 B","控制面 A","控制面 B"}
    assert all(node.get("up")==1 for node in runtime["nodes"].values())
    assert runtime["ingress"].get("up")==1 and runtime["ingress"].get("nexus_healthy_gateways")==2
    for label,m in runtime["nodes"].items():
        if label.startswith("控制面"):
            assert m["jvm_memory_used_bytes"]>0 and m["disk_free_bytes"]<=m["disk_total_bytes"]
        else:
            assert m["nexus_active"]>=0 and m["nexus_cache_hits_total"]>=0
    targets=prom("targets")["activeTargets"]
    assert {t["labels"]["instance"] for t in targets if t["labels"]["job"]=="java"}=={"127.0.0.1:19100","127.0.0.1:19134","127.0.0.1:19135"}
    bus=os.path.exists(".local/event-bus")
    extra=set()
    if os.path.exists(".local/observe"):
        extra.update({"loki","tempo","collector"})
    if os.path.exists(".local/pitr"):
        extra.add("backup")
    assert len(targets)==7+int(bus)+len(extra) and all(x["health"]=="up" for x in targets)
    assert extra=={x["labels"]["component"] for x in targets if x["labels"]["job"]=="platform"}
    pools=prom("query?query=nexus_pgbouncer_total_xact_count")["result"]
    assert {x["metric"]["database"] for x in pools}=={"nexus","nexus_vectors"}
    names={r["name"] for g in prom("rules")["groups"] for r in g["rules"] if r["health"]=="ok"}
    assert {"NexusEventRelayStalled","NexusControlPoolPressure","NexusSingleWorkerLost","NexusBudgetOwnerMismatch"}<=names
    if os.path.exists(".local/quorum"):
        assert "NexusJetStreamDegraded" in names
        for metric,expected in (("nexus_bus_cluster_enabled",1),("nexus_bus_current_replicas",3)):
            assert [float(r["value"][1]) for r in prom("query?query="+metric)["result"]]==[expected]
    if bus:
        assert {"NexusBusUnavailable","NexusBusBacklog","NexusBusDeadLetters"}<=names
        for metric in ("nexus_bus_connected","nexus_bus_oldest_seconds"):
            values=prom("query?query="+metric)["result"]
            assert len(values)==1
            value=float(values[0]["value"][1])
            assert (value==1 if metric=="nexus_bus_connected" else value<60)
    for metric in ["nexus_budget_owner","nexus_workers_online","nexus_policy","nexus_pending","nexus_relay_oldest_seconds","nexus_healthy_gateways"]:
        v=[float(x["value"][1]) for x in prom("query?query="+metric)["result"]]
        print(metric,v)
        assert v
        if metric=="nexus_workers_online":assert len(v)==2 and 2<=v[0]==v[1]<=6
        if metric=="nexus_budget_owner":assert v==[float(pulse["billingActive"])]*2
        if metric=="nexus_policy":assert v==[project["policy"]["version"]]*2
        if metric=="nexus_healthy_gateways":assert v==[2]
    auth={"Authorization":"Basic "+base64.b64encode(("admin:"+os.environ["GRAFANA_PASSWORD"]).encode()).decode()}
    base="http://127.0.0.1:19206/api/"
    panels=check.call(base+"dashboards/uid/nexus",headers=auth)["dashboard"]["panels"]
    pool_panels=check.call(base+"dashboards/uid/nexus-job-pool",headers=auth)["dashboard"]["panels"]
    assert len(pool_panels)==6
    panels=panels+pool_panels
    if os.path.exists(".local/quorum") and os.path.exists(".local/observe"):
        ops=check.call(base+"dashboards/uid/nexus-ops",headers=auth)["dashboard"]["panels"]
        assert len(ops)==12 and ops[-1]["datasource"]["uid"]=="nexus-loki"
        panels+=ops[:-1]
        print("已配置 Loki 日志面板，具体日志由关联测试检查")
    for panel in panels:
        expr=urllib.parse.quote_plus(panel["targets"][0]["expr"])
        assert check.call(base+"datasources/proxy/uid/nexus/api/v1/query?query="+expr,headers=auth)["data"]["result"],panel["title"]
    print("Prometheus",len(targets),"Grafana",len(panels),"Jaeger",check.call("http://127.0.0.1:19215/api/services")["data"])
    for path in ("","/pulse","/governance/profiles","/governance/trace/search","/governance/daily","/governance/quality","/governance/savings","/ops/incidents"):
        admin(path)
        times=[]
        for _ in range(7):
            start=time.perf_counter()
            admin(path)
            times.append(round((time.perf_counter()-start)*1000))
        print(path or "workspace","median_ms",statistics.median(times),"max_ms",max(times),flush=True)
if __name__=="__main__":verify()
