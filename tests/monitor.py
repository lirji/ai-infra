from urllib.parse import quote_plus
"""核对实际 Prometheus 目标与 Grafana 面板及数据源返回值，不输出凭证。"""
from check import call,base64,os,time
def verify():
    targets=call("http://127.0.0.1:19105/api/v1/targets")["data"]["activeTargets"]
    live=os.path.isfile(".local/openai-profile")
    ports={19100,19101,19102,19109,19120} if live else {19100,19101,19102}
    actual={int(x["labels"]["instance"].split(":")[-1]) for x in targets if x["health"]=="up"}
    assert actual==ports and len(targets)==len(ports),("缺少健康采集端口",sorted(ports-actual),"额外端口",sorted(actual-ports))
    if live:
        result=call("http://127.0.0.1:19105/api/v1/query?query=nexus_healthy_gateways")["data"]["result"]
        assert len(result)==1 and result[0]["value"][1]=="2"
    header={"Authorization":"Basic "+base64.b64encode(("admin:"+os.environ["GRAFANA_PASSWORD"]).encode()).decode()}
    base="http://127.0.0.1:19106/api/"
    dashboard=call(base+"dashboards/uid/nexus",headers=header)["dashboard"]
    assert len(dashboard["panels"])==20
    for p in dashboard["panels"]:
        name=p["targets"][0]["expr"]
        series=call(base+"datasources/proxy/uid/nexus/api/v1/query?query="+quote_plus(name),headers=header)["data"]["result"]
        assert series and series[0]["metric"]["job"]=="gateway",name
    print(f"Prometheus {len(ports)}/{len(ports)} up · Grafana 20/20 panels returned series")

if __name__=="__main__":
    for _ in range(12):
        try:
            verify()
            break
        except (AssertionError,OSError):
            time.sleep(2)
    else:verify()
