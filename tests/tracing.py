"""需要本地监控栈。验证网关与异步控制面跨度的实际父子关系。"""
from check import call, ask, manage, key, json, time, os


def run():
    rules=manage("/alerts",p=1,user="admin")
    from pathlib import Path
    configured={line.split(":",1)[1].strip() for line in (Path(__file__).resolve().parents[1]/"monitor/rules.yml").read_text().split("  - name: nexus-runtime")[0].splitlines() if line.strip().startswith("- alert:")}
    assert configured=={r["name"] for r in rules}
    assert {"NexusSlowMapper","NexusGatewayDegraded","NexusIngressDown","NexusRedisErrors","NexusDecisionLoss","NexusWorkersOffline","NexusUsageIsolation","NexusReleaseFailed"} <= {r["name"] for r in rules} and all(r["health"]=="ok" for r in rules)
    live=manage(p=1,user="admin").get("live")
    if live:
        item=manage("/keys",dict(label="真实链路测试",hours=1),p=1,user="admin")
        from check import wait
    else:
        assert manage()["enabled"]=="mock" and manage()["history"][0]["provider"]=="mock"
        item=key()
    try:
        if live:wait(lambda:manage(p=1,user="admin")["policy"]["ack"]>=item["version"])
        with ask(item,"trace-private-fixture",raw=True) as res:
            trace=res.headers["X-Trace-Id"]
            rid=res.headers["X-Request-Id"]
            res.read()
        for _ in range(30):
            try:
                result=call("http://127.0.0.1:19115/api/traces/"+trace)
            except AssertionError as e:
                if e.args[0][1]!=404:raise
            else:
                raw=json.dumps(result)
                assert all(secret not in raw for secret in (item["secret"], "trace-private-fixture", os.environ["CONTROL_SERVICE_TOKEN"]))
                if not result.get("data"):
                    time.sleep(.5)
                    continue
                data=result["data"][0]
                spans={s["operationName"]:s for s in data["spans"]}
                if {"gateway.request","gateway.queue","model.chat","control.usage","http post /internal/v1/usage"}.issubset(spans):
                    root=spans["gateway.request"]
                    assert any(t["key"]=="request.id" and t["value"]==rid for t in root["tags"])
                    for name in ["gateway.queue","model.chat","control.usage"]:
                        assert spans[name]["references"][0]["spanID"]==root["spanID"]
                    java=spans["http post /internal/v1/usage"]
                    assert java["references"][0]["spanID"]==spans["control.usage"]["spanID"]
                    assert data["processes"][java["processID"]]["serviceName"]=="nexus-control"
                    print(f"Jaeger: queue, model and asynchronous metering spans linked; {len(rules)} rules healthy")
                    return
            time.sleep(.5)
        raise TimeoutError("Jaeger 未收到完整链路")
    finally:
        manage("/keys/"+item["id"]+"/revoke",{},p=1 if live else 2,user="admin" if live else "team")


if __name__=="__main__":
    run()
