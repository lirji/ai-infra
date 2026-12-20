#!/bin/bash
# 只在本次新建的临时数据库运行双协调器竞争和故障实验。
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
export NEXUS_TEST_BATCH_DB="nexus_batch_test_$(openssl rand -hex 10)"
docker compose exec -T db createdb -U nexus "$NEXUS_TEST_BATCH_DB"
trap 'docker compose exec -T db dropdb -U nexus "$NEXUS_TEST_BATCH_DB"' EXIT
docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U nexus -d "$NEXUS_TEST_BATCH_DB" < control/src/main/resources/db/migration/V9__coordinator.sql
docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U nexus -d "$NEXUS_TEST_BATCH_DB" < control/src/main/resources/db/migration/V11__worker_heartbeat.sql
docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U nexus -d "$NEXUS_TEST_BATCH_DB" < control/src/main/resources/db/migration/V13__schedule.sql
docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U nexus -d "$NEXUS_TEST_BATCH_DB" < control/src/main/resources/db/migration/V17__dispatch.sql
grep '^alter table batch_cipher add column work_units' control/src/main/resources/db/migration/V19__operations.sql | docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U nexus -d "$NEXUS_TEST_BATCH_DB"
docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U nexus -d "$NEXUS_TEST_BATCH_DB" < control/src/main/resources/db/migration/V39__batch_summary.sql
(cd gateway && go test -race -count=1 -v -run '^TestSharedCoordinators$')
