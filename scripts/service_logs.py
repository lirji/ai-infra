"""按原生服务启动边界归档大日志。运行期间只查元数据，不截断、不清理历史。"""
from datetime import datetime, timezone
from pathlib import Path
import os
import stat
import tempfile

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


def open_log(path):
    """仅在原进程退出后调用。先预留唯一文件名，同目录原子移动，归档失败保留原文件。"""
    if log_size(path)>=LIMIT:
        stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        fd,archive=tempfile.mkstemp(dir=path.parent,prefix=f"{path.name}.{stamp}.",suffix=".archive")
        os.close(fd)
        try:
            path.replace(archive)
        except OSError:
            Path(archive).unlink(missing_ok=True)
            raise
    return open(path,"ab",opener=lambda name,flags:os.open(name,flags|os.O_NOFOLLOW,0o600))
