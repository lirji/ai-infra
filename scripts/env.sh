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
