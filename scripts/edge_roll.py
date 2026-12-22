"""同一工作区内交接管理入口。预热进程不拥有独立数据、预算或模型凭据。"""
import argparse
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

from availability import check_sso, credential_name, probe, pulse_header, pulse_status, read_local
from site_release import digest, read_file, replace


LOCAL=Path(".local")
BUILD=Path("edge/target/edge-1.0-SNAPSHOT.jar")
PULSE="/admin/v1/projects/2/pulse"
HANDOFF="nexus-openai-edge-handoff"
SWITCH="/tmp/nexus-edge-switch"
IDLE=Path(__file__).with_name("release-idle.sql").read_text()


class Refused(Exception):
    """只对外报告固定的检查阶段，不打印命令或上游正文。"""


def require(value,reason):
    if not value:
        raise Refused(reason)


def run(*args,stdin=None,timeout=60):
    env={k:os.environ[k] for k in ("PATH","HOME","DOCKER_CONFIG","TMPDIR","JAVA_HOME","LANG") if k in os.environ}
    env.update(NEXUS_LIVE="1",NEXUS_PROVIDER="openai")
    return subprocess.check_output(args,text=True,env=env,input=stdin,timeout=timeout,stderr=subprocess.DEVNULL).strip()


def docker(*args,**kwargs):
    return run("docker","--context","desktop-linux",*args,**kwargs)


def service(*args):
    return run(sys.executable,"scripts/process.py",*args)


def file_hash(path):
    return digest(read_file(path))


def wait_listen(check):
    """只重试不携带用户凭据的监听检查。认证失败、限流和错版必须立即中止。"""
    end=time.monotonic()+60
    while time.monotonic()<end:
        try:
            if check():return
        except (subprocess.CalledProcessError,OSError,http.client.HTTPException):
            pass
        time.sleep(.4)
    raise Refused("管理入口未按时监听")


class Native:
    native=True
    site=19104
    db="nexusai-db-1"
    marker=LOCAL/"warm-edge.active"
    pid=LOCAL/"warm-edge.pid"
    package=LOCAL/"warm-edge.jar"

    def preflight(self,resume):
        service("check","console","control")
        if resume:
            service("check","warm-edge")
            if not self.active():service("check","edge")
        else:
            service("check","edge")
            for path in (self.marker,self.pid,self.package,LOCAL/"warm-edge.identity"):
                require(not os.path.lexists(path),"已有预热进程或上次交接记录")
            with socket.socket() as sock:
                # 刚退出的进程可能留下 TIME_WAIT，按实际服务的复用规则检查，仍拒绝并存监听者。
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                sock.bind(("127.0.0.1",19140))
                sock.listen(1)

    def start(self):
        service("start","warm-edge")

    def active(self):
        if not os.path.lexists(self.marker):return False
        require(read_file(self.marker)==read_file(self.pid),"原生交接标记归属异常")
        return True

    def route(self,warm):
        if self.active()==warm:return
        if warm:
            service("check","warm-edge")
            replace(self.marker,read_file(self.pid),0o600)
        else:
            self.marker.unlink()

    def validate(self,warm,expected,headers):
        name="warm-edge" if warm else "edge"
        port=19140 if warm else 19100
        service("check",name)
        require(file_hash(LOCAL/(name+".jar"))==expected,"原生边缘包有变化")
        pid=read_file(LOCAL/(name+".pid")).decode()
        def listening():
            rows=run("lsof","-nP","-a","-p",pid,"-iTCP","-sTCP:LISTEN","-Fn",timeout=4)
            if f"n127.0.0.1:{port}" not in rows.splitlines() or read_local(port,"/actuator/health").get("status")!="UP":
                return False
            # 管理代理首次转发会初始化路由和连接池。先走公开登录配置，不重复发认证请求。
            check_sso(read_local(port,"/admin/v1/sso"))
            return True
        wait_listen(listening)
        service("check",name)
        return read_local(port,PULSE,headers)

    def restart(self):
        service("restart","edge")

    def stop(self,expected):
        require(not self.active(),"预热进程仍在接流")
        service("stop","warm-edge")
        if self.package.exists() and file_hash(self.package)==expected:
            self.package.unlink()


# Docker 同网络空间中端口可见并不意味着当前进程拥有它。只认可 JVM 自己的监听 socket。
LISTEN=r"""
port=$(printf '%04X' "$1")
inode=$(awk -v port=":$port" '$4=="0A" && substr($2,length($2)-4)==port {print $10}' /proc/net/tcp /proc/net/tcp6)
test -n "$inode"
for fd in /proc/1/fd/*; do
  if [ "$(readlink "$fd")" = "socket:[$inode]" ]; then
    exec curl -q -fs --noproxy "*" --max-time 2 "http://127.0.0.1:$1/actuator/health"
  fi
done
exit 1
"""


class Docker:
    native=False
    site=19204
    db="nexus-openai-db-1"

    def preflight(self,resume):
        self.web=docker("inspect","-f","{{.Id}}","nexus-openai-web-1")
        self.pod=docker("inspect","-f","{{.Id}}","nexus-openai-pod-1")
        self.image=docker("image","inspect","-f","{{.Id}}","nexus-local/java:current")
        prior=docker("ps","-aq","--no-trunc","--filter","name=^/"+HANDOFF+"$")
        if resume:
            require(prior,"未找到要恢复的预热容器")
            self.warm=prior
            self.owned()
        else:
            require(not prior and not self.active(),"已有预热容器或上次交接标记")
            docker("exec",self.pod,"sh","-ec",
                   """awk -v port=":$1" '$4=="0A" && substr($2,length($2)-4)==port {exit 1}' /proc/net/tcp /proc/net/tcp6""",
                   "edge",f"{19140:04X}")

    def owned(self):
        # 退出与恢复只操作由此入口在当前共享网络中启动的进程，拒绝同名容器。
        fmt='{{.Name}} {{index .Config.Labels "ai.nexus.roll"}} {{.HostConfig.NetworkMode}} {{.HostConfig.LogConfig.Type}}'
        value=docker("inspect","-f",fmt,self.warm)
        require(value==f"/{HANDOFF} edge container:{self.pod} none","预热容器归属异常")

    def start(self):
        self.warm=docker("run","--rm","--pull=never","-d","--network","container:"+self.pod,
            "--name",HANDOFF,"--label","ai.nexus.roll=edge","--log-driver","none",
            "--security-opt","no-new-privileges:true","--memory","640m","--cpu-shares","3072",
            "-e","SERVER_PORT=19140",self.image,"-Xmx192m","-jar","edge.jar")
        require(re.fullmatch("[a-f0-9]{64}",self.warm),"预热容器编号无效")
        self.owned()

    def active(self):
        state=docker("exec",self.web,"sh","-ec",
            'test ! -L "$1"; if test -d "$1"; then echo warm; else test ! -e "$1"; echo main; fi',"edge",SWITCH)
        require(state in ("main","warm"),"Web 路由标记无效")
        return state=="warm"

    def route(self,warm):
        if self.active()!=warm:
            docker("exec",self.web,"mkdir" if warm else "rmdir",SWITCH)

    def validate(self,warm,expected,headers):
        cid=self.warm if warm else docker("inspect","-f","{{.Id}}","nexus-openai-edge-1")
        port="19140" if warm else "19100"
        require(docker("exec",cid,"sha256sum","/app/edge.jar").split()[0]==expected,"容器边缘包有变化")
        def listening():
            raw=docker("exec",cid,"sh","-ec",LISTEN,"edge",port,timeout=6)
            if json.loads(raw).get("status")!="UP":return False
            info=docker("exec",cid,"curl","-q","-fs","--noproxy","*","--max-time","3","--max-filesize","8192",
                        f"http://127.0.0.1:{port}/admin/v1/sso")
            check_sso(json.loads(info))
            return True
        wait_listen(listening)
        # 认证头只经标准输入传给已确认监听归属的进程，不能进入命令行或容器配置。
        raw=docker("exec","-i",cid,"curl","-q","-fs","--noproxy","*","--max-time","3",
                   "--max-filesize","8192","-H","@-",f"http://127.0.0.1:{port}"+PULSE,
                   stdin="".join(k+": "+v+"\n" for k,v in headers.items()))
        return json.loads(raw)

    def restart(self):
        require(self.image==docker("image","inspect","-f","{{.Id}}","nexus-local/java:current"),
                "Java 镜像在换版时改变")
        # edge 在基础编排中定义，与状态、身份及任务覆盖文件无关。禁止连带更新其他服务。
        docker("compose","-f","deploy/docker/compose.yaml","up","-d","--no-deps","--pull","never",
               "--force-recreate","--wait","--wait-timeout","120","edge",timeout=180)

    def stop(self,expected):
        require(not self.active(),"预热容器仍在接流")
        self.owned()
        docker("stop","-t","45",self.warm)


def idle(app):
    require(read_file(LOCAL/"budget/owner").strip()==b"native","预算归属已变化")
    require(not (LOCAL/"roll.lock").exists() and not (LOCAL/"standby.active").exists(),"控制面正在切换")
    value=docker("exec",app.db,"psql","-XqAt","-v","ON_ERROR_STOP=1","-U","nexus","-d","nexus","-c",IDLE)
    require(value=="0","当前工作区有有效密钥或在途任务")


def check_path(native,slot,headers,version=None):
    """两端分别核对自己的策略和预算，不对另一工作区的策略版本作相等假设。"""
    check=probe("pulse",headers,native=native,detail=True,expected_edge=slot)
    require(check["status"]=="ok" and check.get("billing") is native,"实际路由、策略或预算未通过")
    if version is not None:
        require(check.get("version")==version,"入口与已核验进程的策略版本不一致")
    require(type(check.get("ms")) is int and 0<=check["ms"]<=1000,"管理心跳超过一秒预算")
    gateway=probe("ready",{},native=native)
    require(gateway["status"]=="ok","双网关未就绪")
    require(type(gateway.get("ms")) is int and 0<=gateway["ms"]<=1000,"入口就绪超过一秒预算")


def check_slot(app,warm,headers,version=None,peer=None):
    slot="warm" if warm else "main"
    for index in range(3):
        if index:time.sleep(.5)
        check_path(app.native,slot,headers,version)
        if peer is not None:
            # 预热 JVM 可能挤占另一工作区资源。停旧进程前复核对端，拒绝时不再重复认证。
            try:check_path(not app.native,"main",peer)
            except Refused as exc:raise Refused("另一工作区检查失败，"+str(exc)) from None


def handoff(app,expected,headers,resume,peer):
    """停止旧服务是分界点。此前失败退回原端口，此后失败保留预热进程，禁止盲目清理。"""
    if not resume:app.start()
    try:
        state=pulse_status(app.validate(True,expected,headers),True)
        require(state["status"]=="ok" and state["billing"] is app.native,"预热未通过")
        app.route(True)
        version=state["version"]
        check_slot(app,True,headers,version,peer)
        idle(app)
        require(file_hash(BUILD)==expected,"换版期间构建包变化")
    except BaseException:
        if not resume:
            app.route(False)
            # 拒绝或限流时不可用同一账号补探，只确认原端口仍能提供公开配置。
            check_sso(read_local(app.site,"/admin/v1/sso",expected_edge="main"))
            app.stop(expected)
        raise
    print("预热与入口三次检查通过，开始交接",flush=True)
    try:
        app.restart()
        state=pulse_status(app.validate(False,expected,headers),True)
        require(state["status"]=="ok" and state["billing"] is app.native,"正式进程未通过")
        require(state["version"]==version,"交接期间本工作区策略版本发生变化")
        app.route(False)
        check_slot(app,False,headers,version)
    except BaseException:
        app.route(True)
        print("回切未确认，保留预热进程。排查后使用 --resume 继续",file=sys.stderr)
        raise
    app.stop(expected)
    print("正式端口、策略和预算三次核验通过，已回收预热进程")


def execute(app,resume):
    require((LOCAL/"openai-profile").is_file() and run("docker","context","show")=="desktop-linux",
            "仅限已初始化的本机 Docker Desktop 工作区")
    with (LOCAL/"budget/switch.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        idle(app)
        app.preflight(resume)
        # 进程可能在任一次换路的前后被打断，以实际入口为准，恢复也不得跳过归属和包版本检查。
        warm=resume and app.active()
        headers=pulse_header(app.site,expected_edge="warm" if warm else "main")
        # 恢复模式只恢复已核验的同库交接，不能因另一工作区故障把预热长期留在主路由。
        peer=None if resume else pulse_header(19204 if app.native else 19104,expected_edge="main")
        os.environ.pop(credential_name(),None)
        check_slot(app,warm,headers)
        handoff(app,file_hash(BUILD),headers,resume,peer)


if __name__=="__main__":
    os.umask(0o077)
    def interrupted(*args):
        raise Refused("交接收到终止信号")
    signal.signal(signal.SIGTERM,interrupted)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace",choices=("native","docker"))
    parser.add_argument("--resume",action="store_true",help="继续同一候选的交接，预热进程必须仍在运行")
    args=parser.parse_args()
    try:
        execute(Native() if args.workspace=="native" else Docker(),args.resume)
    except Refused as exc:
        sys.exit(str(exc))
    except (subprocess.SubprocessError,OSError,ValueError,TypeError,KeyError,http.client.HTTPException) as exc:
        sys.exit("管理入口交接中止，请检查进程、挂载和路由状态。错误类型 "+type(exc).__name__)
