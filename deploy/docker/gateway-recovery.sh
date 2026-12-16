# 由 roll-gateways 加载。只在预算锁内处理本轮修改的节点，不覆盖共享 current 标签。
audit_roll(){
  printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$roll_log" >&2
}
roll_allowed(){
  [[ ! -e "$stop_file" ]] && idle && spare_ready
}
# 更新成功需要连续三轮就绪，短暂复活不算成功。
stable_pair(){
  local good=0 i
  for i in {1..30};do
    [[ ! -e "$stop_file" ]] || return 1
    if ready;then good=$((good+1));else good=0;fi
    if ((good>=3));then return 0;fi
    sleep 1
  done
  return 1
}
# 用本次启动之前容器实际使用的镜像恢复，失败时只尝试一次，保留备用节点。
restore_nodes(){
  local entry node image tag actual
  for entry in "$@";do
    node=${entry%%=*}
    image=${entry#*=}
    tag="$restore_repo:restore-${image#sha256:}"
    roll_allowed || return 1
    audit_roll "restore $node $image" || return 1
    docker image tag "$image" "$tag" || return 1
    printf 'services:\n  %s:\n    image: %s\n' "$node" "$tag" |
      compose -f - up --no-deps --pull never --wait --wait-timeout 100 -d "$node" || return 1
    actual=$(docker inspect -f '{{.Image}}' "$(compose ps -q "$node")") || return 1
    [[ "$actual" == "$image" ]] && stable_pair || return 1
    audit_roll "restored $node $image" || return 1
  done
}
roll_pair(){
  local node image
  local changed=()
  for node in peer gateway;do
    roll_allowed && ready || { audit_roll "paused before $node";return 1; }
    image=$(docker inspect -f '{{.Image}}' "$(compose ps -q "$node")") || return 1
    [[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
    if [[ $node == peer ]];then changed=("peer=$image")
    else changed=("gateway=$image" "${changed[@]}");fi
    audit_roll "updating $node previous=$image" || return 1
    if compose up --no-deps --wait --wait-timeout 100 -d "$node" && stable_pair;then
      audit_roll "ready $node" || return 1
    else
      audit_roll "failed $node"
      if ! restore_nodes "${changed[@]}";then
        keep_spare=1
        audit_roll "manual intervention required"
      fi
      return 1
    fi
  done
}
