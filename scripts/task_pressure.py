"""按冻结清单逐节点复核分钟计数、空间和积压。只生成离线建议，不修改执行池。"""
import argparse
from pathlib import Path
from v9_evaluation import array,canonical,digest,fields,integer,read,require,token

COUNTERS=("sent","confirmed","replayed","isolated")
LEVELS=("NORMAL","REDUCE_IMPORT","STOP_BACKGROUND")


class PressureSampler:
    """压测进程的本地计数器。发起先占在途，已知结果才转入终态，重复采集不改变计数。"""

    def __init__(self,node,boot):
        from threading import Lock
        self.lock=Lock()
        self.state=dict.fromkeys((*COUNTERS,"pending"),0)
        self.node=token(node)
        self.boot=token(boot)
        self.latencies=[]

    def send(self,count):
        count=integer(count,1)
        with self.lock:
            self.state["sent"]+=count
            self.state["pending"]+=count

    def settle(self,outcome,count,elapsed_ms):
        require(outcome in COUNTERS[1:])
        count=integer(count,1)
        elapsed_ms=integer(elapsed_ms)
        with self.lock:
            require(count<=self.state["pending"])
            self.state[outcome]+=count
            self.state["pending"]-=count
            self.latencies.append(elapsed_ms)

    def sample(self,at,disk):
        """按采样间隔清空延迟，累计计数始终不清零。"""
        with self.lock:
            values=sorted(self.latencies)
            p95=values[(95*len(values)-1)//100] if values else 0
            self.latencies.clear()
            return dict(self.state,node=self.node,boot=self.boot,at=at,p95Ms=p95,
                        freeBytes=disk.free,totalBytes=disk.total,errors=0)


def inspect(plan,samples):
    """一个清单只覆盖同一计数单位及同一代拓扑。缺一节点就不能推断该分钟总体容量。"""
    fields(plan,"schema start minutes nodes unit p95LimitMs")
    require(plan["schema"]=="task-pressure/1" and plan["unit"] in ("EVENT","PAGE"))
    start=integer(plan["start"])
    minutes=integer(plan["minutes"],1,1440)
    limit=integer(plan["p95LimitMs"],1)
    nodes=[token(v) for v in array(plan["nodes"],64)]
    require(len(set(nodes))==len(nodes) and start%60==0)
    fields(samples,"schema plan rows")
    require(samples["schema"]=="task-pressure-samples/1" and samples["plan"]==digest(plan))
    rows={}
    for row in array(samples["rows"],(minutes+1)*len(nodes),0):
        fields(row,"node boot at sent confirmed replayed isolated pending p95Ms freeBytes totalBytes errors")
        node=token(row["node"])
        token(row["boot"])
        at=integer(row["at"],start,start+minutes*60)
        require(at%60==0 and node in nodes and (node,at) not in rows)
        for key in (*COUNTERS,"pending","p95Ms","errors"):
            integer(row[key])
        integer(row["freeBytes"],0,integer(row["totalBytes"],1))
        rows[node,at]=row
    issues=[]
    changes=[]
    frozen=False
    level=high=low=0
    stalls=dict.fromkeys(nodes,0)
    totals=dict.fromkeys(COUNTERS,0)
    valid=0
    intervals=[]
    bad=set()
    for at in range(start,start+minutes*60+1,60):
        pressure=stop=invalid=False
        draining=True
        delta=dict.fromkeys(COUNTERS,0)
        pending_change=0
        for i,node in enumerate(nodes):
            current=rows.get((node,at))
            prior=rows.get((node,at-60))
            def alert(code):
                issues.append([at,i+1,code])
            if not current:
                alert("MISSING")
                invalid=True
                stalls[node]=0
                continue
            if current["errors"] or current["sent"]!=sum(current[k] for k in (*COUNTERS[1:],"pending")):
                alert("DATA_ERROR")
                stop=invalid=True
                bad.add((node,at))
            if 100*current["freeBytes"]<30*current["totalBytes"]:
                alert("DISK_LOW")
                pressure=True
                if 100*current["freeBytes"]<15*current["totalBytes"]:
                    stop=True
            if current["p95Ms"]>limit:
                pressure=True
                alert("LATENCY")
            if at==start:
                continue
            if not prior or (node,at-60) in bad or prior["boot"]!=current["boot"] or any(current[k]<prior[k] for k in COUNTERS):
                alert("NO_CONTINUITY")
                invalid=True
                stalls[node]=0
                continue
            pending_change+=current["pending"]-prior["pending"]
            for k in COUNTERS:
                delta[k]+=current[k]-prior[k]
            if current["pending"] and current["pending"]>=prior["pending"]:
                draining=False
            stalled=current["pending"] and current["confirmed"]-prior["confirmed"]<=current["sent"]-prior["sent"]
            stalls[node]=stalls[node]+1 if stalled else 0
            if stalls[node]>=5:
                alert("BACKLOG")
                pressure=True
        old=level
        if invalid:
            frozen=True
        if stop:
            level=2
            high=low=0
        elif invalid or at==start:
            high=low=0
        else:
            high=high+1 if pressure else 0
            low=low+1 if draining and not pressure else 0
            if high>=3:
                level=min(2,level+1)
                high=0
            elif low>=5 and not frozen:
                level=max(0,level-1)
                low=0
        if level!=old:
            changes.append([at,LEVELS[level]])
        if at!=start and not invalid:
            require(delta["sent"]==sum(delta[k] for k in COUNTERS[1:])+pending_change)
            intervals.append(dict(delta,at=at,pendingChange=pending_change))
            valid+=1
            for k in COUNTERS:
                totals[k]+=delta[k]
    return dict(scope="OFFLINE",unit=plan["unit"],plan=digest(plan),samples=digest(samples),
                validMinutes=valid,intervals=intervals,totals=None if frozen else totals,freeze=frozen,
                level=LEVELS[level],changes=changes,issues=issues)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan",type=Path)
    parser.add_argument("samples",type=Path)
    parser.add_argument("--pin",required=True)
    args=parser.parse_args()
    try:
        plan=read(args.plan)
        require(digest(plan)==args.pin)
        report=inspect(plan,read(args.samples))
    except (ValueError,TypeError,KeyError,OSError,RecursionError,OverflowError):
        print('{"freeze":true,"reason":"INVALID_PRESSURE_DATA"}')
        raise SystemExit(2)
    print(canonical(report))
    raise SystemExit(int(bool(report["issues"])))
