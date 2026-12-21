"""资源复盘不跨重启归并，不把短测、缺样或增长告警当成长稳通过。"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from resource_window import summarize

def sample(i):
    return dict(up=1,scrapes=12,heap=40000000+i,fds=23,connections=2,started=1,timeouts=0,waiting=0)

rows={i:sample(i) for i in range(4320)}
assert summarize(19134,rows,4320)["stable"]
assert not summarize(19102,rows,60)["complete"]
assert not summarize(19134,rows,4321)["complete"]
rows[33]["up"]=0
assert summarize(19134,rows,1440)["down"]==1
assert summarize(19134,rows,1440)["continuous"]==1406
rows[33]["up"]=1
rows[40]["scrapes"]=9
assert summarize(19134,rows,1440)["gaps"]==1
rows[40]["scrapes"]=12
for i in range(720,1440):
    rows[i].update(fds=99,heap=200000000,timeouts=1)
result=summarize(19134,rows,1440)
assert not result["stable"] and result["alerts"]==["fds","heap","timeouts"]
for i in range(720,1440):
    rows[i].update(started=2)
result=summarize(19134,rows,1440)
assert result["segments"]==2 and not result["alerts"] and not result["stable"]
assert result["continuous"]==720 and result["restarts"]==1 and result["observed"]==1440
del rows[721]
result=summarize(19134,rows,1440)
assert result["continuous"]==718 and result["restarts"]==1 and result["segments"]==3
del rows[1439]
assert summarize(19134,rows,1440)["continuous"]==0
gateway={i:dict(up=1,scrapes=12,heap=100,fds=23,connections=1,started=1,receipts=i*5,
                 jobs=0,receipt_age=0,job_age=0) for i in range(60)}
gateway[2]["job_age"]=125
assert summarize(19109,gateway,60)["alerts"]==["job_age","receipts"]
print("PASS segmented process windows, gaps, stale backlog, heap, pool and FD growth")
