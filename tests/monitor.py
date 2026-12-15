from urllib.parse import quote_plus
"""核对实际 Prometheus 目标与 Grafana 面板及数据源返回值，不输出凭证。"""
from check import call,base64,os,time
def verify():
    targets=call("http://127.0.0.1:19105/api/v1/targets")["data"]["activeTargets"]
    assert len(targets)==3 and all(x["health"]=="up" for x in targets)
    header={"Authorization":"Basic "+base64.b64encode(("admin:"+os.environ["GRAFANA_PASSWORD"]).encode()).decode()}
    base="http://127.0.0.1:19106/api/"
    dashboard=call(base+"dashboards/uid/nexus",headers=header)["dashboard"]
    assert len(dashboard["panels"])==20
    for p in dashboard["panels"]:
        name=p["targets"][0]["expr"]
        series=call(base+"datasources/proxy/uid/nexus/api/v1/query?query="+quote_plus(name),headers=header)["data"]["result"]
        assert series and series[0]["metric"]["job"]=="gateway",name
    print("Prometheus 3/3 up · Grafana 20/20 panels returned series")

if __name__=="__main__":
    for _ in range(12):
        try:
            verify()
            break
        except (AssertionError,OSError):
            time.sleep(2)
    else:verify()
