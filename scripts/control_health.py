"""控制面逐台换版探针。未监听可短时等待，认证拒绝和协议不符立即停止。"""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError

from availability import AUTH_STOP, login_header, pulse_status, read_local


NATIVE={"control":19101,"standby-control":19141,"edge":19100}
DOCKER={"control":19134,"control-peer":19135}
PULSE="/admin/v1/projects/2/pulse"
TRANSIENT=(502,503,504)
PENDING=object()


class Refused(Exception):
    """仅回显固定原因，禁止将请求头、错误响应或子进程输出带入控制台。"""


def status(code):
    if code==200:return True
    if code in TRANSIENT:return False
    if "http_"+str(code) in AUTH_STOP:
        raise Refused(f"心跳认证拒绝或限流，HTTP {code}，不再重试")
    raise Refused("心跳 HTTP 状态异常，停止换版")


def native_pulse(name,pid):
    """启动期间只探测本机固定端口。监听进程和公开登录方式均匹配后才发送认证头。"""
    port=NATIVE[name]
    os.kill(pid,0)
    proc=subprocess.run(["lsof","-nP","-a","-p",str(pid),"-iTCP","-sTCP:LISTEN","-Fn"],
                        text=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=4,
                        env={"PATH":os.environ["PATH"]})
    if proc.returncode==1:return PENDING
    proc.check_returncode()
    if f"n127.0.0.1:{port}" not in proc.stdout.splitlines():
        return PENDING
    header=login_header(read_local(port,"/admin/v1/sso"))
    return read_local(port,PULSE,header)


# curl 不跟随跳转。即使限长或超时，也先检查已收到的 HTTP 状态，不能把 401 重试成锁定。
REQUEST=r"""
test "$SERVER_PORT" = "$1"
if test -f /run/secrets/identity; then
  test -n "$ADMIN_PASSWORD"
  token=$(printf "admin:%s" "$ADMIN_PASSWORD" | base64 -w0)
else
  test -n "$TEAM_PASSWORD"
  token=$(printf "team:%s" "$TEAM_PASSWORD" | base64 -w0)
fi
printf "Authorization: Basic %s\n" "$token" |
  curl -q -s --noproxy "*" --max-time 1.5 --max-filesize 8192 -H @- -H "X-Nexus: console" \
    -w '\n%{http_code}' "http://127.0.0.1:$1$2"
"""


def docker_pulse(name,cid):
    """凭据留在由 Compose 选定的容器。先检查状态码，不解析或输出错误正文。"""
    if not re.fullmatch("[a-f0-9]{64}",cid):
        raise Refused("无法确认控制面容器")
    env={k:os.environ[k] for k in ("HOME","PATH","DOCKER_CONFIG","TMPDIR") if k in os.environ}
    proc=subprocess.run(["docker","--context","desktop-linux","exec",cid,"/start","sh","-euc",REQUEST,
                         name,str(DOCKER[name]),PULSE],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                        timeout=6,env=env)
    body,_,raw=proc.stdout.rpartition(b"\n")
    if not re.fullmatch(rb"[0-9]{3}",raw):
        raise Refused("容器心跳响应不完整")
    if raw==b"000" and proc.returncode in (7,28,52,56):return PENDING
    if not status(int(raw)):return PENDING
    proc.check_returncode()
    if len(body)>8192:raise Refused("容器心跳响应过长")
    return json.loads(body)


def wait(fetch,native):
    """保留连续三轮同步要求。只有明确的启动暂态才打断计数并继续等待。"""
    stable=0
    deadline=time.monotonic()+(90 if native else 36)
    for attempt in range(90 if native else 12):
        if attempt:time.sleep(1)
        if time.monotonic()>=deadline:break
        try:
            started=time.perf_counter()
            data=fetch()
            if data is not PENDING:
                # 包括本机监听归属核验或容器内探针启动，慢成功同样不能推进滚动。
                if time.perf_counter()-started>1:
                    raise Refused("控制面探针超过一秒预算，停止换版")
                result=pulse_status(data,True)
                if result["billing"] is not native:
                    raise Refused("预算归属与工作区不符")
                if result["status"]=="ok" and (native or read_local(19220,"/ready")==2):
                    stable+=1
                    if stable==3:return
                    continue
        except HTTPError as exc:
            exc.close()
            status(exc.code)
        except URLError as exc:
            if not isinstance(exc.reason,(ConnectionError,TimeoutError)):raise
        except (ConnectionError,TimeoutError):
            pass
        stable=0
    raise Refused("心跳或双网关未稳定")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("native","docker"))
    parser.add_argument("name",choices=sorted(NATIVE.keys()|DOCKER.keys()))
    parser.add_argument("container",nargs="?")
    args=parser.parse_args()
    if args.mode=="native" and args.name in NATIVE and args.container is None:
        pid=int(Path(".local",args.name+".pid").read_text())
        if pid<2:raise Refused("原生进程编号无效")
        wait(lambda:native_pulse(args.name,pid),True)
    elif args.mode=="docker" and args.name in DOCKER and args.container:
        wait(lambda:docker_pulse(args.name,args.container),False)
    else:raise Refused("未知控制面实例")


if __name__=="__main__":
    try:
        main()
    except Refused as exc:
        sys.exit(str(exc))
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError,http.client.HTTPException) as exc:
        sys.exit("控制面心跳未通过，停止换版。错误类型 "+type(exc).__name__)
