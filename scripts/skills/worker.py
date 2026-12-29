"""仅加载随仓签入的纯计算技能，在接收业务输入前关闭文件访问、联网和子进程。"""
import ctypes as c
import errno
import json
from pathlib import Path
import resource
import socket
import sys

OUTPUT_LIMIT=1024*1024


def restrict():
    """隔离配置不受支持时终止，调用者不能选择跳过隔离。"""
    resource.setrlimit(resource.RLIMIT_CPU,(7,8))
    resource.setrlimit(resource.RLIMIT_FSIZE,(OUTPUT_LIMIT,OUTPUT_LIMIT))
    if sys.platform=="linux":
        resource.setrlimit(resource.RLIMIT_AS,(256*1024**2,)*2)
        lib=c.CDLL("libseccomp.so.2")
        lib.seccomp_init.restype=c.c_void_p
        lib.seccomp_syscall_resolve_name.argtypes=[c.c_char_p]
        lib.seccomp_rule_add.argtypes=[c.c_void_p,c.c_uint32,c.c_int,c.c_uint]
        lib.seccomp_load.argtypes=[c.c_void_p]
        ctx=lib.seccomp_init(0x00050000|errno.EPERM)
        if not ctx:
            raise OSError("filter_init")
        calls=("read write close fstat lseek brk mmap mprotect munmap mremap madvise futex getpid gettid "
               "rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack clock_gettime getrandom exit exit_group")
        for name in calls.split():
            nr=lib.seccomp_syscall_resolve_name(name.encode())
            if nr>=0 and lib.seccomp_rule_add(ctx,0x7fff0000,nr,0):
                raise OSError("filter_rule")
        if lib.seccomp_load(ctx):
            raise OSError("filter_load")
    elif sys.platform=="darwin":
        lib=c.CDLL("/usr/lib/libsandbox.dylib")
        profile=b"(version 1)(allow default)(deny network*)(deny file-read*)(deny file-write*)(deny process-exec)(deny process-fork)"
        if lib.sandbox_init(profile,0,None):
            raise OSError("sandbox_init")
    else:
        raise OSError("unsupported_system")


def main():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from skills.__main__ import TOOLS, LIMIT, execute, unique, dump
    from skills.bound import versions
    _,code,artifact=sys.argv
    if code not in TOOLS or versions()[code]["artifact"]!=artifact:
        return 3
    # 确保后续读写复用既有描述符，禁止在解析数据后动态加载模块。
    sys.stdin.buffer.fileno()
    sys.stdout.buffer.fileno()
    restrict()
    def bind_test():
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
        return listener
    for probe in (bind_test,lambda:open(__file__,"rb")):
        try:
            probe().close()
        except PermissionError:
            continue
        return 3
    data=sys.stdin.buffer.read(LIMIT+1)
    if len(data)>LIMIT:
        return 3
    try:
        payload=json.loads(data.decode(),object_pairs_hook=unique)
        result=execute(code,payload)
    except (ValueError,RecursionError,OverflowError,TypeError,KeyError):
        result=dict(status="invalid",error="invalid_export")
    output=dump(result).encode()
    if len(output)>OUTPUT_LIMIT:
        return 3
    sys.stdout.buffer.write(output)
    return {"pass":0,"review":1,"invalid":2}[result["status"]]


if __name__=="__main__":
    sys.exit(main())
