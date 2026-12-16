#!/bin/bash
# 只在本机备用副本空闲时演练节点退出。异常退出时仍然恢复节点。
set -euo pipefail
cd "$(dirname "$0")/.."
compose(){ docker compose -f deploy/docker/compose.yaml "$@"; }
[[ $(cat .local/budget/owner) == native ]]
[[ $(compose exec -T db psql -U nexus -XAt -c "select count(*) from batch_cipher where waiting>0 or worker is not null") == 0 ]]
expect_online(){
  python3 - "$1" <<'PY'
from scripts.soak import docker_sample
import sys,time
expected=int(sys.argv[1])
for _ in range(25):
    rows,healthy=docker_sample()
    if all(r["workers_online"]==expected and r["up"]==1 for r in rows.values()) and healthy==(expected==2):
        print("双网关确认节点数",expected,flush=True)
        break
    time.sleep(1)
else:raise SystemExit("节点数与预期不符")
PY
}
expect_online 2
trap 'compose start worker1' EXIT
compose stop worker1
expect_online 1
compose exec -T worker2 /gateway probe-worker
compose start worker1
trap - EXIT
expect_online 2
compose exec -T worker1 /gateway probe-worker
