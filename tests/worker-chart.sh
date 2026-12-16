#!/bin/bash
# 本地渲染和拒绝路径检查，无需向集群写入资源。
set -euo pipefail
cd "$(dirname "$0")/.."
chart=deploy/worker
args=(--set coordinator=https://coordinator.internal)
helm lint "$chart" "${args[@]}"
if helm template nexus "$chart" --set coordinator=http://insecure.internal >/dev/null 2>&1;then exit 1;fi
if helm template nexus "$chart" "${args[@]}" --set minReplicas=1 >/dev/null 2>&1;then exit 1;fi
if helm template nexus "$chart" "${args[@]}" --set autoscaling.enabled=true >/dev/null 2>&1;then exit 1;fi
helm template nexus "$chart" "${args[@]}" --set autoscaling.enabled=true --set autoscaling.prometheus=https://prom.internal |grep '^kind: ScaledObject$'

if [[ ${1:-} == --live ]]; then
  helm template nexus "$chart" "${args[@]}" --set autoscaling.enabled=true --set autoscaling.prometheus=https://prom.internal |
    python3 -c '
import json,sys,urllib.parse,urllib.request
expr=next(line.strip()[7:].strip(chr(39)) for line in sys.stdin if line.strip().startswith("query: "))
def values(q):
    args=urllib.parse.urlencode({"query":q})
    with urllib.request.urlopen("http://127.0.0.1:19205/api/v1/query?"+args,timeout=5) as r:
        return [float(v["value"][1]) for v in json.load(r)["data"]["result"]]
items=values(expr)
assert len(items)==1 and items[0]>=0,items
assert not values(expr.replace("gateway","nonexistent_nexus_job"))
print("实时队列",items[0],"缺失指标不会误报为零")
'
fi
