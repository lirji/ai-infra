set -eu
umask 077
mkdir -p .local
if [ ! -f .local/env ]; then
  for key in DB_PASSWORD CONTROL_SERVICE_TOKEN ADMIN_PASSWORD TEAM_PASSWORD GRAFANA_PASSWORD; do
    echo "$key=$(openssl rand -hex 20)"
  done > .local/env
fi
set -a
. .local/env
set +a
export PATH="$PWD/.local/go/bin:$PATH"
# 工作节点只接收独立派生的调度凭据。
export NEXUS_WORKER_TOKEN="$(printf '%s' "batch-worker-v1/$CONTROL_SERVICE_TOKEN" | openssl dgst -sha256 | awk '{print $NF}')"
