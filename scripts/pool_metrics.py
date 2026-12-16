"""只在容器回环上发布 PgBouncer 数值指标。查询失败返回 503，不复用旧值。"""
import csv
import os
import subprocess
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path

def rows(view):
    output=subprocess.check_output(["psql","-X","-w","--csv","-h","127.0.0.1","-p","19434",
        "-U","pool_monitor","-d","pgbouncer","-c","show "+view],
        env={"PATH":os.environ["PATH"],"PGPASSWORD":Path("/run/secrets/pool-monitor").read_text()},
        stderr=subprocess.DEVNULL,text=True,timeout=3)
    return csv.DictReader(output.splitlines())

def collect():
    result=[]
    for view,fields in (("pools",("cl_active","cl_waiting","sv_idle","sv_active")),
                        ("stats",("total_xact_count","total_query_count","total_wait_time"))):
        for row in rows(view):
            db=row["database"]
            if db not in ("nexus","nexus_vectors") or row.get("user","nexus")!="nexus":continue
            labels='{database="'+db+'"}'
            for key in fields:
                result.append("nexus_pgbouncer_"+key+labels+" "+str(int(row[key])))
            if view=="pools":
                seconds=int(row["maxwait"])+int(row["maxwait_us"])/1e6
                result.append("nexus_pgbouncer_maxwait_seconds"+labels+" "+str(seconds))
    return ("\n".join(result)+"\n").encode()

class Metrics(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path!="/metrics":return self.send_error(404)
        try:data=collect()
        except (OSError,ValueError,KeyError,subprocess.SubprocessError):
            return self.send_error(503)
        self.send_response(200)
        self.send_header("Content-Type","text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(data)
if __name__=="__main__":
    HTTPServer(("127.0.0.1",19435),Metrics).serve_forever()
