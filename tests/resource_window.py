"""复盘使用实际采集密度，不跨进程拼接峰值或把短测当作完整一天。"""
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from resource_window import FIELDS, read_window, required_fields, summarize


def sample(i,target=19134,started=1):
    fields=required_fields(target)
    row={k:0 for k in fields}
    row.update({k+"_samples":12 for k in fields})
    row.update(up=1,scrapes=12,heap=40000000+i,fds=23,started=started,earliest=started,changes=0)
    if target not in (19102,19109):
        row["regions"]=3
    if "connections" in fields:row["connections"]=2
    return row


for target in (19100,19101,19134,19135,19102,19109):
    rows={i:sample(i,target) for i in range(4320)}
    for length in (1,3,1440,4320):
        result=summarize(target,rows,length)
        assert result["stable"] and result["observed"]==result["continuous"]==length
    for field in required_fields(target):
        # 服务每分钟均在线，也不能掩盖关键指标仅有一个样本或整段未上报。
        rows[1][field+"_samples"]=1
        result=summarize(target,rows,4)
        assert result["sparse"]==1 and result["observed"]==3 and result["incomplete"]=={field:1}
        assert result["continuous"]==2 and result["segments"]==2 and not result["stable"]
        del rows[1][field]
        assert summarize(target,rows,4)["missing"]==1
        rows[1]=sample(1,target)
assert 'min by(instance)(count_over_time(jvm_memory_used_bytes' in FIELDS["heap_samples"]
rows={i:sample(i) for i in range(1440)}
assert not summarize(19102,rows,60)["complete"]
assert not summarize(19134,rows,1441)["complete"]
rows[33]["up"]=0
result=summarize(19134,rows,1440)
assert result["down"]==1 and result["gaps"]==0 and result["continuous"]==1406
rows[33]["up"]=1
rows[40]["scrapes"]=9
assert summarize(19134,rows,1440)["gaps"]==1
rows[40].update(scrapes=12,regions=2)
assert summarize(19134,rows,1440)["incomplete"]=={"heap":1}
rows[40]=sample(40)
for i in range(720,1440):
    rows[i].update(fds=99,heap=200000000,timeouts=1)
result=summarize(19134,rows,1440)
assert not result["stable"] and result["alerts"]==["fds","heap","timeouts"]
for i in range(720,1440):
    rows[i].update(started=2,earliest=2)
result=summarize(19134,rows,1440)
assert result["segments"]==2 and not result["alerts"] and not result["stable"]
assert result["continuous"]==720 and result["restarts"]==1 and result["observed"]==1440
del rows[721]
result=summarize(19134,rows,1440)
assert result["continuous"]==718 and result["restarts"]==1 and result["segments"]==3
del rows[1439]
assert summarize(19134,rows,1440)["continuous"]==0
gateway={i:dict(sample(i,19109),receipts=i*5) for i in range(60)}
gateway[2]["job_age"]=125
assert summarize(19109,gateway,60)["alerts"]==["job_age","receipts"]
# 一分钟内两次重启且极值很大，下一分钟不能重复登记，同一轮的峰值也不能继承。
cross={0:sample(0),1:dict(sample(1,started=3),earliest=1,changes=2,heap=999999999),
       2:sample(2,started=3)}
result=summarize(19134,cross,3)
assert result["restarts"]==2 and result["mixed"]==1 and result["observed"]==2
assert result["continuous"]==1 and result["latest"]["peaks"]["heap"]==40000002
cross[1].update(earliest=2,changes=1)
assert summarize(19134,cross,3)["restarts"]==2
assert summarize(19134,cross,2)["continuous"]==0
# 同一实例重复、超窗、非数值或告警响应都要停止统计。
row=dict(metric=dict(instance="127.0.0.1:19134",measure="started"),values=[[120,"55"]])
for records in ([row,row],[dict(row,values=[[121,"55"]])],[dict(row,values=[[120,"NaN"]])]):
    with patch("resource_window.read_local",return_value=dict(status="success",data=dict(result=records))):
        try:read_window(False,120,2)
        except ValueError:pass
        else:raise AssertionError("错误采样进入复盘")
with patch("resource_window.read_local",return_value=dict(status="success",warnings=["partial"],data=dict(result=[]))):
    try:read_window(False,120,2)
    except ValueError:pass
    else:raise AssertionError("不完整响应进入复盘")
print("PASS all required resource series, partial sampling, outages, mixed minutes and 24/72 hour windows")
