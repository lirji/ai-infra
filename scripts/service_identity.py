"""只管理本工作区由 process.py 创建的独立进程组。记录当前身份，不保留历史。"""
from contextlib import closing, contextmanager
import errno
import fcntl
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time

from service_logs import discard_log


@contextmanager
def lifecycle_lock(directory):
    """完整启停序列加锁，避免两个命令同时读取空 PID 或交叉覆盖新记录。"""
    fd=os.open(directory/".services.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        _validate_record(fd,".services.lock")
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _validate_record(fd,name):
    meta=os.fstat(fd)
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink!=1 or meta.st_uid!=os.getuid() or meta.st_size>256:
        raise RuntimeError("拒绝使用可疑的服务记录 "+name)


def _read(path):
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        _validate_record(fd,path.name)
        return os.read(fd,257).decode("ascii").strip()
    finally:
        os.close(fd)


def _write(path,content):
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,delete=False) as tmp:
        tmp.write(content)
    try:
        Path(tmp.name).replace(path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _exists(pid):
    try:
        os.kill(pid,0)
        return True
    except ProcessLookupError:
        return False


def _snapshot(pid):
    """读取启动标识、工作目录和实际命令。不读取或输出进程环境变量。"""
    if sys.platform.startswith("linux"):
        proc=Path("/proc")/str(pid)
        fields=(proc/"stat").read_text().rsplit(")",1)[1].split()
        if fields[0]=="Z":
            return None
        tick=Path("/proc/sys/kernel/random/boot_id").read_text().strip()+"-"+fields[19]
        argv=(proc/"cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        return (proc.stat().st_uid,int(fields[2]),tick,(proc/"cwd").resolve(strict=True),
                os.fsdecode(argv[0]),[os.fsdecode(arg) for arg in argv[1:]])
    env={"PATH":os.environ["PATH"],"TZ":"UTC0","LC_ALL":"C"}
    text=subprocess.check_output(["ps","-ww","-p",str(pid),"-o","uid=,pgid=,state=,lstart=,command="],
                                 text=True,env=env,timeout=3,stderr=subprocess.DEVNULL)
    fields=text.strip().split(None,8)
    if fields[2].startswith("Z"):
        return None
    cwd=subprocess.check_output(["lsof","-nP","-a","-p",str(pid),"-d","cwd","-Fn"],
                                 text=True,env=env,timeout=3,stderr=subprocess.DEVNULL)
    directory,=[line[1:] for line in cwd.splitlines() if line.startswith("n")]
    exe,_,args=fields[8].partition(" ")
    return int(fields[0]),int(fields[1])," ".join(fields[3:8]),Path(directory).resolve(),exe,args


def _matches(path,command,exe,args):
    program=command[0]
    if program=="python3":
        if not re.fullmatch(r"python(?:3(?:[.]\d+)?)?",Path(exe).name.lower()):
            return False
    elif "/" in program:
        if exe not in (program,str(path.parent.parent/program)):
            return False
    elif Path(exe).name!=program:
        return False
    # JVM 执行的是专用副本。仅接受本服务的完整 JAR 路径和内存参数。
    expected=command[1:]
    if program=="java":
        expected=[*expected[:-1],str(path.with_suffix(".jar"))]
    return args==(expected if isinstance(args,list) else " ".join(expected))


def _identify(path,pid,command,registered=None):
    """已退出返回空。发现 PID 复用时保留现场，禁止停止、重启和清理旧文件。"""
    if pid<=1 or pid>=2**31:
        raise ValueError("无效的服务 PID")
    if not _exists(pid):
        return None
    try:
        row=_snapshot(pid)
    except (OSError,subprocess.SubprocessError,ValueError,IndexError):
        if not _exists(pid):
            return None
        raise RuntimeError("无法确认服务进程 "+path.stem) from None
    if row is None:
        return None
    uid,group,started,cwd,exe,args=row
    identity=f"{path.stem} {pid} {started}"
    if (uid!=os.getuid() or group!=pid or cwd!=path.parent.parent or not _matches(path,command,exe,args)
            or (registered is not None and registered!=identity)):
        raise RuntimeError("进程归属与服务记录不符 "+path.stem)
    return identity


def inspect_service(path,command):
    """兼容原有纯数字 PID。旧版两个同名网关还必须由各自监听端口确认角色。"""
    raw=_read(path)
    saved=_read(path.with_suffix(".identity"))
    if raw is None:
        if saved is not None:
            raise RuntimeError("服务身份缺少 PID "+path.stem)
        return None,None
    if not re.fullmatch("[1-9][0-9]{0,9}",raw):
        raise ValueError("无效的服务 PID")
    pid=int(raw)
    identity=_identify(path,pid,command,saved)
    if identity and saved is None and path.stem in ("gateway","peer"):
        port=19102 if path.stem=="gateway" else 19109
        listeners=subprocess.check_output(["lsof","-nP","-a","-p",raw,"-iTCP","-sTCP:LISTEN","-Fn"],
                                          text=True,timeout=3,stderr=subprocess.DEVNULL)
        if f"n127.0.0.1:{port}" not in listeners.splitlines():
            raise RuntimeError("旧版网关角色不符 "+path.stem)
    return pid,identity


def _terminate(path,pid,command,identity):
    """可用时用内核 PID 描述符固定目标。其他平台在发送前再次核实启动时间和参数。"""
    # 管理入口等待已接收的写入排空，不能在 Spring 的关闭预算到期前强行回收。
    timeout=42 if path.stem in ("edge","warm-edge") else 30 if path.stem in ("control","standby-control") else 8
    fd=None
    try:
        if hasattr(os,"pidfd_open") and hasattr(signal,"pidfd_send_signal"):
            try:
                fd=os.pidfd_open(pid)
            except OSError as exc:
                if exc.errno!=errno.ENOSYS:
                    raise
        if sys.platform=="darwin":
            # macOS 在退出期间先释放工作目录，反复读取 lsof 会误报身份异常。
            # 先订阅这个 PID 当前实例的退出，再核对启动身份，确认后只发一次信号。
            with closing(select.kqueue()) as queue:
                event=select.kevent(pid,filter=select.KQ_FILTER_PROC,
                                    flags=select.KQ_EV_ADD|select.KQ_EV_ONESHOT,fflags=select.KQ_NOTE_EXIT)
                queue.control([event],0,0)
                if not _identify(path,pid,command,identity):
                    return
                os.kill(pid,signal.SIGTERM)
                events=queue.control(None,1,timeout)
                if not events or events[0].flags & select.KQ_EV_ERROR or not events[0].fflags & select.KQ_NOTE_EXIT:
                    raise RuntimeError(path.stem+" 未确认退出")
                return
        if not _identify(path,pid,command,identity):
            return
        if fd is not None:
            signal.pidfd_send_signal(fd,signal.SIGTERM)
            # 退出时 /proc 中命令行和工作目录先于 PID 消失。内核句柄可直接确认退出。
            waiter=select.poll()
            waiter.register(fd,select.POLLIN)
            if not waiter.poll(timeout*1000):
                raise RuntimeError(path.stem+" 仍在运行")
            return
        else:
            os.kill(pid,signal.SIGTERM)
    except ProcessLookupError:
        return
    finally:
        if fd is not None:
            os.close(fd)
    deadline=time.monotonic()+timeout
    while _exists(pid):
        time.sleep(.1)
        if not _identify(path,pid,command,identity):
            return
        if time.monotonic()>deadline:
            raise RuntimeError(path.stem+" 仍在运行")


def prepare(path,command,action):
    """返回是否需要新建进程。只有原进程确已结束才清理其 PID、身份和独占日志。"""
    pid,identity=inspect_service(path,command)
    if identity and action=="start":
        return False
    if identity:
        _terminate(path,pid,command,identity)
    if pid is not None:
        discard_log(path.with_suffix(".log"))
        path.with_suffix(".identity").unlink(missing_ok=True)
        path.unlink()
    return action!="stop"


def register(path,command,proc,rolling):
    """保留原有 PID 文件格式，身份旁文件只随当前进程存在。"""
    try:
        # 刚 exec 的子进程可能尚未发布完整参数。只对自己的直接子进程短暂重读。
        for attempt in range(6):
            try:
                identity=_identify(path,proc.pid,command)
                break
            except RuntimeError:
                if attempt==5 or proc.poll() is not None:
                    raise
                time.sleep(.025)
        if not identity:
            raise RuntimeError(path.stem+" 启动失败")
        _write(path,str(proc.pid))
        _write(path.with_suffix(".identity"),identity)
        if rolling:
            _write(path.with_suffix(".rolling"),str(proc.pid))
    except BaseException:
        # 创建者还持有直接子进程句柄。登记失败不留下无人管理的服务。
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=30)
        raise
