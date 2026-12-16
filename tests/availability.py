"""复现半分钟区间内短时故障、策略不同步、缺测与截断窗口。"""
from datetime import datetime, timezone
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.availability_report import summarize


def sample(i):
    return dict(time=datetime.fromtimestamp(i,timezone.utc).isoformat(),
                ready=dict(status="ok",ms=5),pulse=dict(status="ok",ms=15))


rows=[sample(i) for i in range(31)]
rows[3]["pulse"]["status"]="http_503"
rows[4]["pulse"]["status"]="unsynced"
rows[20]["ready"]["status"]="single"
report=summarize(rows,31)
assert report["p99_success_ms"] == {"ready":5,"pulse":15} and report["window_end"]==86400
assert report["incidents"]==2 and not report["passed"]
assert [x["recovery_seconds"] for x in report["recent"]]==[2,1]
rows.pop(5)
report=summarize(rows,31)
assert report["gaps"]==1 and report["recent"][0]["recovery_seconds"] is None
assert not summarize([sample(0),sample(86399)],86400)["passed"]
assert summarize((sample(i) for i in range(86400)),86400)["passed"]
print("PASS short outage, recovery, missing interval, 24h coverage")
assert not summarize([sample(0),sample(86399)],86400,259200)["completed"]
assert summarize((sample(i) for i in range(259200)),259200,259200)["passed"]

# 首轮心跳故意等到第二轮启动才超时，验证慢探针不再阻塞下一个采样点。
import io,json,threading
from unittest.mock import patch
from scripts import availability

second=threading.Event()
first=threading.Event()
def delayed(kind,header):
    if kind=="pulse":
        if not first.is_set():
            first.set()
            assert second.wait(3), "慢心跳阻塞了后续采样"
            return dict(status="TimeoutError",ms=1500)
        second.set()
    return dict(status="ok",ms=5)

out=io.StringIO()
with patch.object(availability,"probe",delayed):
    availability.sample_window(out,{},1.9)
history=[json.loads(line) for line in out.getvalue().splitlines()]
assert len(history)==2 and history[0]["pulse"]["status"]=="TimeoutError"
report=summarize(history,datetime.fromisoformat(history[-1]["time"]).timestamp())
assert not report["gaps"] and report["incidents"]==1 and not report["passed"]
assert 0 < report["recent"][0]["recovery_seconds"] <= 1.5
print("PASS slow pulse, ordered sampling and recovery")
