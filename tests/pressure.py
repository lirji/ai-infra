"""回环控制面并发阶梯。先建立连接，同步放行，分别统计成功、背压和重复回执。"""
import asyncio
from collections import Counter
from itertools import cycle
import json
import time
from urllib.parse import urlsplit
from uuid import uuid4
import budget
import check


async def read_response(reader):
    # 只计入完整响应到达的时间，连接释放属于后续清理，不把 TCP 挥手计入业务耗时。
    head=(await reader.readuntil(b"\r\n\r\n")).decode("latin1").split("\r\n")
    status=int(head[0].split()[1])
    headers={k.lower():v.strip() for k,v in (line.split(":",1) for line in head[1:] if line)}
    if "content-length" in headers:
        body=await reader.readexactly(int(headers["content-length"]))
    elif headers.get("transfer-encoding","").lower()=="chunked":
        parts=[]
        while True:
            n=int((await reader.readline()).split(b";")[0],16)
            if not n:break
            parts.append(await reader.readexactly(n))
            assert await reader.readline()==b"\r\n"
        while await reader.readline() not in (b"\r\n",b""):pass
        body=b"".join(parts)
    else:
        assert headers.get("connection","").lower()=="close"
        body=await reader.read()
    return status,headers,body


def request(authority,path,headers,body=None):
    payload=b"" if body is None else json.dumps(body).encode()
    head="\r\n".join(f"{k}: {v}" for k,v in headers.items())
    return (f"{'POST' if payload else 'GET'} {path} HTTP/1.1\r\nHost: {authority}\r\n"
            f"Connection: keep-alive\r\nContent-Type: application/json\r\nContent-Length: {len(payload)}\r\n{head}\r\n\r\n").encode()+payload


async def burst(clients,items):
    async def receive(label,reader):
        raw=await read_response(reader)
        elapsed=1000*(time.monotonic()-t)
        return label,elapsed,raw
    t=time.monotonic()
    for (_,packet),(_,writer) in zip(items,clients,strict=True):
        writer.write(packet)
    responses=await asyncio.gather(*(receive(label,reader) for (label,_),(reader,_) in zip(items,clients,strict=True)))
    return time.monotonic()-t,responses


def slo_issues(n,first,rejected,values):
    """首轮单列。按完整样本判断最近秩，避免四舍五入把轻微超标报为达标。"""
    issues=[]
    if rejected:
        issues.append(f"{n} 并发{'首轮' if first else '后续轮次'}拒绝 {rejected} 次")
    if not first:
        for name,limit in (("workspace",100),("billing",300)):
            samples=values[name]
            if not samples:
                issues.append(f"{n} 并发 {name} 缺少成功样本")
            elif 100*sum(t<=limit for t in samples)<95*len(samples):
                issues.append(f"{n} 并发 {name} 后续轮次 P95 超过 {limit} 毫秒")
    return issues


def summary(n,label,elapsed,codes,values,metric):
    good=sum(map(len,values.values()))
    sent=sum(codes.values())
    print("burst",n,label,"requests/s",round(sent/elapsed,1),"success/s",round(good/elapsed,1),
          "429",sent-good,"success",{k:metric(v) for k,v in values.items() if v},flush=True)
    return sent-good


async def stage(host,n,rounds,db,size,key,preset,metric):
    clients=[]
    issues=[]
    try:
        # 每档只建立一次连接，计时覆盖同步发出到完整响应，验证和释放连接在计时外。
        for i in range(0,n,40):
            clients.extend(await asyncio.gather(*(asyncio.open_connection(host.hostname,host.port)
                                                  for _ in range(min(40,n-i)))))
        labels=["receipt" if i%20==0 else "billing" if i%5==1 else "workspace" for i in range(n)]
        for i in range(rounds):
            if i<2:
                total=0
                codes=Counter()
                values={"workspace":[],"billing":[],"receipt":[]}
            rid=uuid4()
            db.sql(f"""insert into reservation(id,project,started,budget,held_usd,owner_key)
                 values('{rid}',2,now(),64,.00001,'{key}')""")
            receipt=dict(id=str(rid),revision=1,project=2,key=str(key),input=14,output=6,cached=0,outcome="SUCCEEDED")
            packet=request(host.netloc,"/internal/v1/usage",budget.HEADERS,receipt)
            # 每个视图独立轮换有权访问的会话，回执始终使用服务凭据，保持同一请求号。
            items=[(label,packet if label=="receipt" else next(preset[label])) for label in labels]
            elapsed,responses=await asyncio.wait_for(burst(clients,items),30)
            total+=elapsed
            for label,ms,(status,response_headers,data) in responses:
                codes[label,status]+=1
                if status==429:
                    assert response_headers.get("retry-after")=="1" and label!="receipt"
                    continue
                assert status==200,(label,status,ms)
                if label=="workspace":assert json.loads(data)["totals"]["requests"]==size
                if label=="billing":
                    invoices=json.loads(data)["invoices"]
                    assert invoices and all(r["status"]=="MATCH" for r in invoices)
                values[label].append(ms)
            if i==0 or i==rounds-1:
                assert all(values.values())
                rejected=summary(n,"first" if not i else f"next-{i}",total,codes,values,metric)
                issues.extend(slo_issues(n,i==0,rejected,values))
            version=db.sql(f"select xmin from usage_record where id='{rid}'")
            url=host.geturl()+"/internal/v1/usage"
            check.call(url,receipt,budget.HEADERS)
            check.call(url,dict(receipt,output=7),budget.HEADERS,status=409)
            assert version and version==db.sql(f"select xmin from usage_record where id='{rid}'")
            assert db.sql(f"""select count(*),sum(r.used),bool_and(r.closed),sum(u.input_tokens+u.output_tokens)
                from usage_record u join reservation r using(project,id) where u.project=2 and u.id='{rid}'""")=="1|20|t|20"
        return issues
    finally:
        for _,writer in clients:writer.close()
        await asyncio.gather(*(writer.wait_closed() for _,writer in clients),return_exceptions=True)


def verify_pressure(base,db,size,readers,home,billing,metric,levels,rounds):
    key=uuid4()
    db.sql(f"""insert into api_key(id,project,digest,label,expires)
         values('{key}',2,repeat('b',64),'fixture',now()+interval '1 day')""")
    authority=urlsplit(base).netloc
    preset={name:cycle([request(authority,path,identity) for identity in readers[name]])
            for name,path in (("workspace",home),("billing",billing))}
    host=urlsplit(base)
    assert host.hostname=="127.0.0.1" and host.scheme=="http"
    issues=[]
    for n in levels:
        issues.extend(asyncio.run(stage(host,n,rounds,db,size,key,preset,metric)))
        # 放行后的首个请求应恢复，无需重启进程或提升数据库连接池。
        for identity in readers["workspace"]:
            assert check.call(base+home,headers=identity)["totals"]["requests"]==size
        for identity in readers["billing"]:
            assert check.call(base+billing,headers=identity)["invoices"]
    metrics=check.call(base+"/actuator/prometheus",raw=True).read().decode()
    print("coalesced",[v for v in metrics.splitlines() if v.startswith(("nexus_receipt_coalesced_total ","nexus_dashboard_coalesced_total ","nexus_session_coalesced_total "))])
    print("PASS post-burst recovery, matching receipts settled once and conflicting replays rejected")
    return issues
