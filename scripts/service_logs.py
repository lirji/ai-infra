"""原生服务仅保留当前运行输出，启动时清空旧内容。"""
import os
import stat

LIMIT=256*1024*1024


def log_size(path):
    try:
        info=path.lstat()
    except FileNotFoundError:
        return 0
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("日志必须是普通文件")
    return info.st_size


def large_logs(directory):
    """只检查带进程记录的服务日志，避免读取正文或列出历史归档。"""
    result={}
    for pid in sorted(directory.glob("*.pid")):
        size=log_size(pid.with_suffix(".log"))
        if size>=LIMIT:
            result[pid.stem]=size
    return result


def discard_log(path):
    """服务已结束后仅删除当前用户独占的普通日志，链接与其他类型保留并报错。"""
    try:
        info=path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.getuid():
        raise ValueError("拒绝移除非独占服务日志")
    path.unlink()


def open_log(path):
    """原进程退出后重置日志。先核对已打开的文件，防止误清链接指向的其他数据。"""
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.getuid():
            raise ValueError("日志必须是当前用户的独立普通文件")
        os.fchmod(fd,0o600)
        os.ftruncate(fd,0)
        return os.fdopen(fd,"ab")
    except BaseException:
        os.close(fd)
        raise
