#!/bin/bash
# 演练后台任务的连接复用、事务隔离和错误密码拒绝。只读业务表，不发起推理。
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose -f deploy/docker/compose.yaml exec -T pool sh -eu <<'SH'
export PGHOST=127.0.0.1 PGPORT=19434 PGUSER=nexus PGDATABASE=nexus PGCONNECT_TIMEOUT=4
if PGPASSWORD=invalid psql -w -XAtc 'select 1' >/dev/null 2>&1;then exit 1;fi
export PGPASSWORD="$(cat /run/secrets/pool-token)"
for PGDATABASE in nexus nexus_vectors;do
    limit=4
    if [ "$PGDATABASE" = nexus_vectors ];then limit=2;fi
    ids=$(seq 12 | xargs -P12 -n1 sh -ec 'psql -w -XAt -c "select pg_backend_pid() from pg_sleep(0.15)"')
    clients=$(echo "$ids" | grep -c '^[0-9][0-9]*$')
    servers=$(echo "$ids" | sort -u | wc -l)
    test "$clients" -eq 12 && test "$servers" -le "$limit" || exit 1
    echo "$PGDATABASE clients=$clients backends=$servers"
    psql -v ON_ERROR_STOP=1 -Xq <<'SQL'
begin;
create temp table nexus_isolation_test (id int) on commit drop;
insert into nexus_isolation_test values (1);
commit;
begin;
create temp table nexus_isolation_test (id int) on commit drop;
rollback;
SQL
done
SH
