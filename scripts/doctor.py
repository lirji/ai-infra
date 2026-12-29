"""只读核对本机双入口和监控。仅固定回环心跳携带认证头，不发送模型请求。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import date
import http.client
import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.parse

from availability import AUTH_STOP, probe, pulse_header, read_local
from service_logs import large_logs
import billing_alerts
from recent import recent

OWNER=Path(".local/budget/owner")
VAULT=Path(".local/use-vault")
HINTS={
    "replicas":"核对主备策略、账本与日汇总差异，禁止直接覆盖和自动切换",
    "vault":"核对本机 Vault 与凭据会话。恢复需授权，不会自动解封",
    "ready":"检查两个网关的就绪状态、策略及内存凭据",
    "pulse":"核对登录配置、项目 2 心跳权限与策略同步。遇到限流请先等待",
    "targets":"检查 Prometheus 采集目标是否齐全且在线",
    "gateways":"核对网关策略、工作节点及预算指标，采集刚恢复时等待两个周期",
    "grafana":"检查 Grafana 和面板数据库",
    "traces":"检查 Jaeger 及本机追踪接收端",
    "billing":"核对本机预算归属文件和两侧实际读数，禁止自动切换",
}


def check_pulse(native):
    header=pulse_header(19104 if native else 19204)
    return probe("pulse",header,native=native,detail=True)


def targets(native):
    port=19105 if native else 19205
    data=read_local(port,"/api/v1/targets?state=active",limit=1024*1024)["data"]["activeTargets"]
    expected={19102,19109,19120,19100,19101} if native else {19102,19109,19120,19100,19134,19135,19435}
    if not native:
        if Path(".local/event-bus").exists():
            expected.add(19283)
        if Path(".local/observe").exists():
            expected.update({19320,8888})
        if Path(".local/pitr").exists():
            expected.add(19340)
    online=[r for r in data if r["health"]=="up"]
    ports={int(row["labels"]["instance"].rsplit(":",1)[-1]) for row in online}
    return dict(status="ok" if expected<=ports and len(online)==len(data) else "degraded",
                up=len(online),total=len(data),missing=sorted(expected-ports))


def gateways(native):
    port=19105 if native else 19205
    # 按节点、版本和采集时间判断，不能用单机或历史时间序列代替双机。
    expr='{job="gateway",__name__=~"up|nexus_policy|nexus_workers_online|nexus_budget_owner"}'
    query=expr+'[20s]'
    rows=read_local(port,"/api/v1/query?"+urllib.parse.urlencode({"query":query}),limit=65536)["data"]["result"]
    nodes={"A":{},"B":{}}
    for row in rows:
        metric=row["metric"]
        node=nodes[metric["node"]]
        name=metric["__name__"]
        stamp,sample=row["values"][-1]
        if stamp!=node.setdefault("sample_at",stamp):
            return dict(status="stale")
        value=float(sample)
        if name in node or not value.is_integer() or value<0:
            raise ValueError("指标重复或无效")
        node[name]=int(value)
    if any(n.get("up")!=1 for n in nodes.values()):
        return dict(status="down")
    versions={n.get("nexus_policy") for n in nodes.values()}
    owners={n.get("nexus_budget_owner") for n in nodes.values()}
    workers=min(n.get("nexus_workers_online",0) for n in nodes.values())
    if len(versions)!=1 or not all(versions) or len(owners)!=1 or not owners<={0,1} or workers<2:
        return dict(status="inconsistent",workers=workers)
    return dict(status="ok",version=versions.pop(),billing=bool(owners.pop()),workers=workers)


def grafana(native):
    ok=read_local(19106 if native else 19206,"/api/health").get("database")=="ok"
    return dict(status="ok" if ok else "database_error")


def traces(native):
    if native:
        with socket.create_connection(("127.0.0.1",19116),timeout=1.5):
            pass
    services=read_local(19115 if native else 19215,"/api/services")["data"]
    if not isinstance(services,list):
        raise ValueError("服务列表无效")
    return dict(status="ok" if "nexus-control" in services else "missing_control")


def vault():
    # 仅获取布尔状态，不能进入初始化、解封、读取密钥或同步凭据的流程。
    env={k:os.environ[k] for k in ("PATH","HOME","DOCKER_CONFIG","TMPDIR") if k in os.environ}
    result=subprocess.run(["docker","--context","desktop-linux","exec","nexus-vault-vault-1",
                           "vault","status","-format=json"],env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=4)
    if result.returncode not in (0,2):
        return dict(status="unavailable")
    state=json.loads(result.stdout)
    return dict(status="ok" if state.get("initialized") is True and state.get("sealed") is False else "sealed")


def safe(fn,*args):
    try:
        return fn(*args)
    except urllib.error.HTTPError as exc:
        exc.close()
        return dict(status="http_"+str(exc.code))
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,http.client.HTTPException,subprocess.SubprocessError) as exc:
        return dict(status=type(exc).__name__)


def billing(owner,checks):
    if owner not in ("native","docker"):
        return dict(status="unknown_owner")
    for name in ("native","docker"):
        pulse=checks[name+".pulse"]
        nodes=checks[name+".gateways"]
        if pulse["status"]!="ok" or nodes["status"]!="ok":
            return dict(status="unverified")
        if pulse["version"]!=nodes["version"]:
            return dict(status="policy_mismatch")
        expected=owner==name
        if pulse.get("billing") is not expected or nodes.get("billing") is not expected:
            return dict(status="owner_mismatch")
    return dict(status="ok",owner=owner)


def fingerprint(container,deep=False):
    """固定回环容器内只读计算摘要，不导出明细、口令、提示词或身份记录。"""
    sources={
        "policy":"select version from policy",
        "deployment_ids":"select project,revision,deployment from route_revision",
        "routing":"""select r.project,r.revision,d.provider,d.model,r.percent,r.baseline,r.automatic,
                    p.revision=r.revision as active,m.context_limit,m.streaming,m.enabled
                    from route_revision r join project p on r.project=p.id
                    join deployment d on d.id=r.deployment
                    left join model_profile m on r.project=m.project and r.deployment=m.deployment""",
        "guards":"select project,version,mode,outbound,injection,inspect,key_rpm,model_rpm,model_allow,preference from gateway_guard",
        "strategy":"select project,version,gap,cutoff,shadow,warning,approved_run from routing_policy",
        "prompts":"select project,version,body,percent,baseline from prompt_revision",
        "limits":"select * from fleet",
        "rates":"select * from openai_text_rate",
    }
    # 无序摘要保留行数与合计，避免拼接整个账本。仅用于变更诊断。
    fields=[f"'{name}',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)] from ({sql}) t)"
            for name,sql in sources.items()]
    timeout=60 if deep else 4
    sql=(f"begin read only;set local statement_timeout='{timeout}s';set local time zone 'UTC';"
         +"select jsonb_build_object("+",".join(fields)+") || ledger_fingerprint("+str(deep).lower()+");rollback;")
    result=subprocess.run(["docker","--context","desktop-linux","exec","-i",container,
        "psql","-XqAt","-v","ON_ERROR_STOP=1","-U","nexus","-d","nexus"],input=sql.encode(),
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=timeout+2,check=True)
    data=json.loads(result.stdout)
    required=set(sources)|set(BILLING_SOURCES)
    if not isinstance(data,dict) or set(data)!=required|{"drift","watermark"}:
        raise ValueError("核对结果不完整")
    for name in required:
        item=data[name]
        if not isinstance(item,list) or len(item)!=2 or not all(type(x) is int for x in item) or item[0]<0:
            raise ValueError("摘要数据无效")
    validate_progress(data)
    return data


# 与 ledger_fingerprint 的固定 C 排序一致。水位不暴露任何单笔身份或金额。
BILLING_SOURCES=("embedding","holds","invoices","reviews","usage")


def validate_progress(data):
    """水位由策略版本和五类账务数据的数量、最后 UTC 日组成。"""
    point=data.get("watermark")
    if (not isinstance(point,list) or len(point)!=2 or type(point[0]) is not int or point[0]<=0
            or not isinstance(point[1],list) or len(point[1])!=len(BILLING_SOURCES) or type(data.get("drift")) is not int or data["drift"]<0):
        raise ValueError("缺少核对水位")
    for name,item in zip(BILLING_SOURCES,point[1]):
        if (not isinstance(item,list) or len(item)!=2 or type(item[0]) is not int or item[0]<0
                or (item[0]==0 and item[1] is not None)
                or (item[0]>0 and not (isinstance(item[1],str) and item[1]))):
            raise ValueError("无效账期水位")
        if name in data and data[name][0]!=item[0]:
            raise ValueError("水位与来源数量不一致")
        # 只有历史用量允许缺少接收时间，PostgreSQL 为此保留负无穷日。
        if item[1] is not None and not (name=="usage" and item[1]=="-infinity"):
            if date.fromisoformat(item[1]).isoformat()!=item[1]:
                raise ValueError("无效账期日期")


def compare_replicas(left,right):
    validate_progress(left)
    validate_progress(right)
    if set(left)!=set(right):raise ValueError("两端诊断范围不一致")
    # 独立登记的部署允许使用不同本地编号，仍逐版本比较实际出口、流量和配置。
    changed=sorted(k for k in left if k not in ("deployment_ids","watermark","drift") and left[k]!=right[k])
    if left["drift"] or right["drift"]:changed.append("drift")
    if left["watermark"]!=right["watermark"]:changed.append("watermark")
    result=dict(status="different" if changed else "ok",differences=changed)
    if left.get("deployment_ids")!=right.get("deployment_ids"):
        result["local_deployment_ids_differ"]=True
    return result


def replicas(deep=False):
    """同时发起只读查询。差异须在第二次快照中仍保持相同，持续写入时显式标为待核。"""
    with ThreadPoolExecutor(max_workers=2) as pool:
        def sample():
            jobs=[pool.submit(fingerprint,db,deep) for db in ("nexusai-db-1","nexus-openai-db-1")]
            return tuple(job.result() for job in jobs)
        before=sample()
        result=compare_replicas(*before)
        if result["status"]=="ok":return result
        time.sleep(.25)
        after=sample()
        result=compare_replicas(*after)
        result["rechecked"]=True
        if result["status"]=="ok":return result
        stable=[k for k in result["differences"] if all(a[k]==b[k] for a,b in zip(before,after))]
        # 只有两轮稳定的差异才给方向。输出行数和日期，不输出记录、令牌或内容摘要。
        if deep and stable:
            left,right=after
            details={}
            for key in stable:
                if key=="watermark":
                    details[key]=[name for i,name in enumerate(BILLING_SOURCES)
                                  if left[key][1][i]!=right[key][1][i]]
                elif key=="drift":
                    details[key]=dict(native=left[key],docker=right[key])
                else:
                    a,b=left[key][0],right[key][0]
                    details[key]=dict(native=a,docker=b,delta=a-b,
                                      cause="count" if a!=b else "content")
                    if key in BILLING_SOURCES:
                        pos=BILLING_SOURCES.index(key)
                        details[key].update(nativeDay=left["watermark"][1][pos][1],
                                            dockerDay=right["watermark"][1][pos][1])
            result["details"]=details
        moving=sorted(set(result["differences"])-set(stable))
        if moving:
            result["pending"]=moving
            result["differences"]=stable
            if not stable:result["status"]="moving"
        return result


def finance(checks, snapshot):
    """展示原生观察值，双端不可核对时不推定预算归属或可比性。"""
    owner=checks["billing"]
    comparable=(owner.get("owner")=="native" and owner["status"]=="ok"
                and checks["replicas"]["status"]=="ok" and snapshot["status"]=="ok"
                and snapshot.get("ageSeconds") is not None)
    return dict(ownerStatus=owner["status"],source="native",snapshotStatus=snapshot["status"],
                sampledAt=snapshot.get("sampledAt"),ageSeconds=snapshot.get("ageSeconds"),
                invoiceGroupsMissing=snapshot.get("missing_invoice"),
                unresolvedRequests=snapshot.get("unresolved"),differenceGroups=snapshot.get("differences"),
                comparable=comparable)


def topology(checks,manifest=None):
    """预期角色只解释观测差异，永远不能免除双端验收。"""
    roles={"native":"required","docker":"required"}
    revision="dual-default"
    if manifest is not None:
        revision=manifest["revision"]
        if not isinstance(revision,str) or not revision or len(revision)>64:
            raise ValueError("拓扑修订无效")
        roles=manifest["roles"]
        if (not isinstance(roles,dict) or set(roles)!={"native","docker"}
                or "required" not in roles.values() or not set(roles.values())<={"required","planned-off"}):
            raise ValueError("拓扑角色无效")
    nodes={}
    for node,role in roles.items():
        probes={k.split(".",1)[1]:v["status"] for k,v in checks.items() if k.startswith(node+".")}
        for name in ("ready","pulse","targets","gateways","grafana","traces"):
            probes.setdefault(name,"missing")
        failed=[name for name,status in probes.items() if status!="ok"]
        # 区分观测缺失、服务未就绪和身份检查失败，不从同时发生推断因果。
        phase=next((label for label,group in (("collection",("targets","traces","grafana")),
                ("readiness",("ready","gateways","vault")),("identity",("pulse",))) if any(k in failed for k in group)),None)
        nodes[node]=dict(role=role,probes=probes,failed=failed,firstCheck=phase)
    return dict(revision=revision,nodes=nodes,sampledAt=int(time.time()),
                dualReady=all(not n["failed"] for n in nodes.values()) and
                all(checks.get(key,{}).get("status")=="ok" for key in ("billing","replicas")))


def diagnose(deep=False):
    tasks={}
    with ThreadPoolExecutor(max_workers=5) as pool:
        # 所有阶段独立执行。心跳串行，避免共享应急密码配置异常时连续触发锁定。
        for name in ("native","docker"):
            native=name=="native"
            tasks[name+".ready"]=pool.submit(safe,lambda n:probe("ready",{},native=n),native)
            for fn in (targets,gateways,grafana,traces):
                tasks[name+"."+fn.__name__]=pool.submit(safe,fn,native)
        tasks["replicas"]=pool.submit(safe,replicas,deep)
        if VAULT.exists():
            tasks["docker.vault"]=pool.submit(safe,vault)
        checks={"native.pulse":safe(check_pulse,True)}
        checks["docker.pulse"]=(dict(status="auth_stopped") if checks["native.pulse"]["status"] in AUTH_STOP
                                else safe(check_pulse,False))
        checks.update({name:f.result() for name,f in tasks.items()})
    checks["billing"]=safe(lambda:billing(OWNER.read_text().strip(),checks))
    failures={key:HINTS[key.split(".")[-1]] for key,v in checks.items() if v["status"]!="ok"}
    # 容量预警独立于在线状态，不能因为历史日志较大就判断服务中断。
    try:
        logs=large_logs(Path(".local"))
    except (ValueError,OSError):
        logs=None
    owner=checks["billing"].get("owner")
    snapshot=safe(lambda:billing_alerts.current(metadata=True))
    alerts={k:v for k,v in snapshot.items() if k not in ("sampledAt","ageSeconds")} if owner=="native" else dict(status="unverified")
    return dict(ok=not failures,checks=checks,issues=failures,large_log_bytes=logs,billing_alerts=alerts,finance=finance(checks,snapshot))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json",action="store_true")
    parser.add_argument("--deep",action="store_true",help="从原始账本完整核对日汇总、摘要和费用投影")
    parser.add_argument("--recent",action="store_true",help="另列最近一小时异常、慢采集、JVM 暂停与连接等待")
    parser.add_argument("--topology",type=Path,help="只读预期角色清单，计划停用不豁免双端验收")
    args=parser.parse_args()
    report=diagnose(args.deep)
    try:
        manifest=json.loads(args.topology.read_text()) if args.topology else None
        report["topology"]=topology(report["checks"],manifest)
    except (ValueError,TypeError,KeyError,OSError):
        parser.error("无法核实拓扑文件，请检查 revision 和 roles")
    if not args.json:
        for node,detail in report["topology"]["nodes"].items():
            print(node,detail["role"],"优先检查",detail["firstCheck"] or "通过")
    if args.recent:
        report["recent"]={name:safe(recent,name=="native") for name in ("native","docker")}
        report["recent_ok"]=all(item["status"]=="ok" for item in report["recent"].values())
        if not args.json:
            for name,item in report["recent"].items():
                print(name,"最近一小时",item["status"])
                for port,row in item.get("nodes",{}).items():print(port,row)
    if args.json:
        print(json.dumps(report,ensure_ascii=False,allow_nan=False))
    else:
        for key,item in report["checks"].items():
            print(f'{key:20} {item["status"]:16}'," ".join(f"{k}={v}" for k,v in item.items() if k!="status"))
        for key,hint in report["issues"].items():
            print(f"  {key} · {hint}")
        alerts=report["billing_alerts"]
        if alerts["status"]=="review":
            print("  已结束 UTC 账期 · {groups} 个异常分组，{missing_invoice} 个缺账单，{differences} 个有差额，{unresolved} 笔待核。请查看费用对账".format(**alerts))
        elif alerts["status"]!="ok":
            print("  账单报告未核实 ·",alerts["status"])
        if report["large_log_bytes"] is None:
            print("  无法读取日志大小，请核对文件类型和权限")
        else:
            for service,size in report["large_log_bytes"].items():
                print(f"  容量提醒 · {service}.log 已达 {size/1024**2:.1f} MiB，检查写入频率和磁盘余量")
    return 0 if report["ok"] and report.get("recent_ok",True) else 1


if __name__=="__main__":
    raise SystemExit(main())
