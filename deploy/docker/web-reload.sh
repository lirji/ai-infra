# 由 docker-openai 提供 compose 函数。预检只解析待部署镜像与挂载，不占用服务端口。
web_preflight(){
  compose run --no-deps --rm --pull never -T --entrypoint nginx web -t
}

web_activate(){
  local before after file path wanted actual
  before=$(compose ps -q web) || return 1
  # 目录挂载可以直接看到原子换页。只在初装或编排、镜像变化时由 Compose 替换容器。
  compose up -d --no-deps --pull never --wait --wait-timeout 120 web || return 1
  after=$(compose ps -q web) || return 1
  [[ -n $after ]] || return 1
  for file in deploy/docker/nginx.conf deploy/sso/identity.stream;do
    path=/etc/nginx/nginx.conf
    if [[ $file == *.stream ]];then path=/etc/nginx/nexus/identity.stream;fi
    wanted=$(shasum -a 256 "$file" | cut -d' ' -f1) || return 1
    actual=$(compose exec -T web sha256sum "$path" | cut -d' ' -f1) || return 1
    [[ -n $wanted && $actual == "$wanted" ]] ||
      { echo "Web 配置挂载不一致，停止发布" >&2;return 1; }
  done
  if [[ $before == "$after" ]];then
    # nginx -s reload 只确认信号已发送。还需看到新 worker，不能把旧连接未退出判为失败。
    compose exec -T web sh -ec '
      nginx -t
      children=/proc/1/task/1/children
      old=" $(cat "$children") "
      nginx -s reload
      for i in $(seq 1 50); do
        sleep .1
        for pid in $(cat "$children"); do
          case "$old" in *" $pid "*) continue;; esac
          if grep -aq "nginx: worker process" /proc/"$pid"/cmdline; then exit 0; fi
        done
      done
      exit 1
    ' || return 1
    echo 'Web 原容器已重载'
  else
    echo 'Web 已完成初装或容器替换'
  fi
}
