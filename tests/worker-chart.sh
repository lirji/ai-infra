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
