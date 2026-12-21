"""旧版原生服务日志的只读检测与停机清理。新服务不创建输出文件。"""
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
