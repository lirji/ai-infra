#!/bin/sh
# 从只读文件加载当前服务所需的参数，镜像、容器配置和命令行不传明文凭据。
set -eu
if [ -f /run/secrets/settings ]; then
    set -a
    . /run/secrets/settings
    set +a
fi
exec "$@"
