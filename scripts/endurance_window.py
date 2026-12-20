"""单次逐秒采样分别验收前 24 小时和完整 72 小时，已有窗口禁止覆盖。"""
from pathlib import Path
from datetime import datetime
import json,os,time,sys,subprocess
from availability import credential_name,run
from availability_report import summarize

path=Path(".local/endurance-72h.jsonl")
def reports(now):
    def rows():
        with path.open() as f:
            for line in f:
                if line.endswith("\n"):
                    yield json.loads(line)
    start=datetime.fromisoformat(next(rows())["time"]).timestamp()
    for hours in (24,72):
        end=start+hours*3600
        def window():
            for row in rows():
                if datetime.fromisoformat(row["time"]).timestamp()>=end:break
                yield row
        report=summarize(window(),now,hours*3600)
        out=path.with_name(f"endurance-{hours}h.report.json")
        tmp=out.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(report,indent=2))
        tmp.replace(out)
    return report

if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]==["--sample"]:
        run(72*3600,output=path)
    elif sys.argv[1:]==["--start"]:
        if path.exists():raise SystemExit("已有独立验收窗口，请保留原始记录")
        # 子进程只接收当前部署读取心跳所需的单个凭据，不继承供应商配置。
        key=credential_name()
        env={"PATH":os.environ["PATH"],key:os.environ[key]}
        proc=subprocess.Popen([sys.executable,__file__,"--sample"],env=env)
        while proc.poll() is None:
            try:proc.wait(timeout=60)
            except subprocess.TimeoutExpired:pass
            if path.exists() and path.stat().st_size:reports(time.time())
        sys.exit(proc.returncode)
    else:
        print(json.dumps(reports(time.time())))
