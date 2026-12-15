#!/bin/bash
# 每次新建隔离网络、匿名数据卷和一对无宿主端口的实例，不连接开发库。
set -euo pipefail
prefix=nexus-drill-$(openssl rand -hex 8)
a=$prefix-a
b=$prefix-b
c=$prefix-c
export POSTGRES_PASSWORD=$(openssl rand -hex 24)
export PGPASSWORD=$POSTGRES_PASSWORD
docker network create --subnet "${DRILL_SUBNET:-10.219.96.0/28}" --internal "$prefix" >/dev/null
cleanup(){
  for node in "$c" "$b" "$a"; do
    if [[ "$(docker inspect -f '{{index .Config.Labels "nexus.drill"}}' "$node" 2>/dev/null || true)" == "$prefix" ]]; then
      docker rm -fv "$node" >/dev/null
    fi
  done
  docker network rm "$prefix" >/dev/null
}
trap cleanup EXIT
start(){
  local node=$1
  shift
  docker run --detach --network "$prefix" --label nexus.drill="$prefix" --name "$node" -e POSTGRES_PASSWORD -e PGPASSWORD postgres:16-alpine "$@" >/dev/null
}
sql(){ docker exec "$1" psql -h 127.0.0.1 -X -Atq -U postgres -v ON_ERROR_STOP=1 -c "$2"; }
await_sql(){
  for i in {1..60}; do
    if [[ "$(sql "$1" "$2" 2>/dev/null || true)" == "$3" ]]; then return; fi
    sleep .5
  done
  echo "隔离库未达到预期状态" >&2
  exit 1
}
start "$a"
await_sql "$a" "select pg_is_in_recovery()" f
docker exec -u postgres "$a" sh -ec 'echo "host replication postgres samenet scram-sha-256" >> "$PGDATA/pg_hba.conf"; pg_ctl reload'
sql "$a" "create table marker(id int primary key); insert into marker values (1)"
start "$b" sh -ec "su-exec postgres pg_basebackup -h $a -U postgres -D /var/lib/postgresql/data -R -X stream; exec docker-entrypoint.sh postgres -c wal_receiver_timeout=3s -c wal_retrieve_retry_interval=1s"
await_sql "$b" "select pg_is_in_recovery()" t
# 断开隔离副本，主库继续提交。不能在落后期间开放副本写入。
docker network disconnect "$prefix" "$b"
await_sql "$b" "select count(*) from pg_stat_wal_receiver" 0
sql "$a" "insert into marker values(2)"
[[ "$(sql "$b" 'select count(*) from marker')" == 1 ]]
if sql "$b" "insert into marker values(9)" 2>/dev/null; then exit 1; fi
docker network connect "$prefix" "$b"
await_sql "$b" "select count(*) from marker" 2
if sql "$b" "insert into marker values(3)" 2>/dev/null; then exit 1; fi
echo "partition, stale standby rejection and replication catch-up OK"
# 先隔离旧主，确认停止且副本已追平测试标记才允许提升。
docker stop -t 10 "$a" >/dev/null
[[ "$(docker inspect -f '{{.State.Running}}' "$a")" == false ]]
# 只移除本次演练的匿名主库卷，验证提升及重建无需旧盘。
[[ "$(docker inspect -f '{{index .Config.Labels "nexus.drill"}}' "$a")" == "$prefix" ]]
docker rm -v "$a" >/dev/null
[[ "$(sql "$b" 'select pg_promote(true,15)')" == t ]]
sql "$b" "insert into marker values(3)"
[[ "$(sql "$b" 'select sum(id) from marker')" == 6 ]]
# 新建副本追随新主，避免把旧时间线的遗留写入带回集群。
start "$c" sh -ec "su-exec postgres pg_basebackup -h $b -U postgres -D /var/lib/postgresql/data -R -X stream; exec docker-entrypoint.sh postgres"
await_sql "$c" "select pg_is_in_recovery()" t
sql "$b" "insert into marker values(4)"
await_sql "$c" "select sum(id) from marker" 10
if sql "$c" "insert into marker values(5)" 2>/dev/null; then exit 1; fi
echo "streaming replication, fencing, promotion, new write and standby rebuild OK"
