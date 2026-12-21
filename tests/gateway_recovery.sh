#!/bin/bash
# 使用独立 Compose 项目，无网络、端口、凭据或持久卷。第二个节点换成不能运行的镜像。
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/docker/gateway-recovery.sh
tmp=$(mktemp -d)
roll_log=$tmp/log
stop_file=$tmp/stop
keep_spare=0
restore_repo="nexus-recovery-test-$$"
compose(){ docker compose -p "nexus-recovery-test-$$" -f "$tmp/pair.yaml" "$@"; }
cleanup(){
  compose down --timeout 1
  for tag in $(docker image ls "$restore_repo" --format '{{.Repository}}:{{.Tag}}');do docker image rm "$tag";done
  rm -r "$tmp"
}
trap cleanup EXIT
cat >"$tmp/pair.yaml" <<'YAML'
services:
  peer: &app
    image: prom/prometheus:v3.5.0
    logging: {driver: "none"}
    network_mode: none
    entrypoint: ["/bin/sh","-c","exec sleep 180"]
    healthcheck:
      test: ["CMD","true"]
      interval: 1s
      retries: 2
  gateway:
    <<: *app
    image: nginx:1.27-alpine
    entrypoint: ["/bin/sh","-c","nginx -v && exec sleep 180"]
YAML
idle(){ return 0; }
spare_ready(){ return 0; }
ready(){ [[ $(compose ps -q --status running | wc -l) -eq 2 ]]; }
compose up -d --pull never --wait --wait-timeout 15
peer=$(docker inspect -f '{{.Image}}' "$(compose ps -q peer)")
gateway=$(docker inspect -f '{{.Image}}' "$(compose ps -q gateway)")
# 第二台要求 nginx，镜像互换后只有第一台能通过健康检查。
sed -e 's|nginx:1.27-alpine|TEMP|' -e 's|prom/prometheus:v3.5.0|nginx:1.27-alpine|' -e 's|TEMP|prom/prometheus:v3.5.0|' "$tmp/pair.yaml" >"$tmp/new"
mv "$tmp/new" "$tmp/pair.yaml"
touch "$stop_file"
if roll_pair;then exit 1;fi
rm "$stop_file"
if roll_pair 2>"$roll_log";then exit 1;fi
[[ $keep_spare == 0 ]]
[[ $(grep -c ' restored ' "$roll_log") == 2 ]]
for node in peer gateway;do
  [[ $(docker inspect -f '{{.Image}}' "$(compose ps -q "$node")") == "${!node}" ]]
done
