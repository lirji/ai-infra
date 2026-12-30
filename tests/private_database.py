"""用指定 PostgreSQL 发行目录创建专用短期实例。只在回环地址监听，不复用业务凭据。"""
from pathlib import Path
import os,socket,secrets,tempfile,subprocess,time
from budget import run
from contextlib import contextmanager

@contextmanager
def temporary_database():
    """提供独立库，允许有意先停止 JVM 再验证崩溃恢复和并发 SQL。"""
    home=Path(os.environ["NEXUS_TEST_PG_BIN"]).resolve()
    with tempfile.TemporaryDirectory() as directory:
        password=secrets.token_urlsafe(28)
        path=Path(directory)
        pw=path/"password"
        pw.write_text(password)
        env={"PATH":str(home)+":/usr/bin:/bin","HOME":directory,"LANG":"C"}
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            port=s.getsockname()[1]
        with (path/"postgres.log").open("x") as log:
            data=str(path/"db")
            subprocess.run([str(home/"initdb"),"-D",data,"-U","nexus","--pwfile="+str(pw),"--auth=scram-sha-256","--encoding=UTF8","--no-locale"],stdout=log,stderr=log,env=env,check=True)
            pw.unlink()
            service=subprocess.Popen([str(home/"postgres"),"-D",data,"-p",str(port),"-h","127.0.0.1","-k",directory,"-c","shared_buffers=32MB"],stdout=log,stderr=log,env=env)
            try:
                for _ in range(100):
                    if service.poll() is not None:raise RuntimeError("独立 PostgreSQL 启动失败")
                    # 监听端口先于恢复完成。按 pg_ctl 使用的实例状态等待，避免首笔 SQL 遇到 starting up。
                    pid=path/"db/postmaster.pid"
                    if pid.exists() and pid.read_text().rstrip().endswith("\nready"):break
                    time.sleep(.1)
                else:raise TimeoutError("数据库未就绪")
                yield port,password
            finally:
                service.terminate()
                service.wait(timeout=30)


def isolated(experiment,extra=None,*,database_ready=None,control_jar=None,audit_log=None):
    with temporary_database() as private:
        if database_ready:database_ready(*private)
        options = {} if control_jar is None else {"control_jar": control_jar}
        if audit_log is not None:options["audit_log"]=audit_log
        run(experiment,extra=extra,private=private,**options)
