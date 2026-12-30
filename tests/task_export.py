"""可重复创建的隔离售后样例。只写新目录，禁止导入正式库。"""
from pathlib import Path
import sys

sys.path.insert(0,"scripts")
from task_cost_import import ingest
from v9_evaluation import canonical, digest
from v9_readiness import digest as raw_digest


def sample(root, stream_id=None):
    root.mkdir(mode=0o700)
    at=1798761600
    request="00000000-0000-4000-8000-000000000042"
    key=dict(tenant="alpha",app="support",task="t42")
    common=dict(start=at,end=at+86400,cutoff=at+172800,mappingRevision="m1",policyRevision="p1")
    m=dict(common,schema="task-sources/1",project=1,source="orders",tenant="alpha",app="support",previous=None,exports={})
    exports={
        "orders":dict(TASKS=[dict(key,created=at,project=1)],
                      OUTCOMES=[dict(key,id="o"+str(i),source="orders",version=i,status=s,at=at+i*10,evidence="fixture")
                                for i,s in enumerate(("OPEN","SOLVED"),1)]),
        "gateway":dict(LINKS=[dict(key,request=request,attempt=1)]),
        "settlement":dict(USAGE=[dict(id=request,project=1,at=at+14,basis="confirmed",nanoUsd=12000000,evidence="synthetic")]),
    }
    scope=dict(source="support-app",project=1,tenantRef="alpha",app="support",mappingRevision="m1")
    base=dict(scope,schema="task-step/1",taskRef="t42",runRef="run-42",streamRef="run-42",attempt=1)
    plan=dict(base,stepRef="plan",parentRef=None,operationRef="plan-op",kind="PLAN",refs=dict(planRevision=1))
    infer=dict(base,stepRef="generate",parentRef="plan",operationRef="infer-op",kind="INFERENCE")
    events=[dict(plan,state="STARTED"),dict(infer,state="STARTED",refs=dict(policyVersion="v2")),
            dict(infer,state="SUCCEEDED",refs=dict(requestId=request,delivery="DELIVERED")),dict(plan,state="SUCCEEDED")]
    recorded=[dict(e,sequence=i,eventId="e"+str(i),occurredAt=at+10+i)
              for i,e in enumerate(events,1)]
    if stream_id:
        domain=dict(schema="task-delivery/2",source="messaging",project=1,tenantRef="alpha",app="support",mappingRevision="m1")
        row=dict(taskRef="t42",receiptRef="delivery-42",requestId=request,operationRef="infer-op",attempt=1,
                 openVersion=1,closeVersion=2,recipientRef="contact-42",deliveredAt=at+20,authorized=True,
                 order=dict(authority="causal",evidenceRef="proof-42",positions=[1,2,3,4,5],
                            openEventId="o1",closeEventId="o2",startDigest=digest(recorded[1]),finishDigest=digest(recorded[2])))
        exports["orders"]["OUTCOMES"][-1]["evidence"]=digest(dict(context=domain,receipt=row))
    for role,parts in exports.items():
        directory=root/role/"1"
        directory.mkdir(parents=True)
        n=sum(map(len,parts.values()))
        header=dict(common,schema="task-import/1",source=role,sequence=1,batchId=role+"-1",previousDigest=None,
                    scope=dict(tenant="alpha",app="support",project=1,role=role),fromExclusive=0,throughInclusive=n,
                    exportedAt=m["cutoff"],basis="confirmed",currency="USD",files=[],evidenceRef="synthetic")
        for kind,rows in parts.items():
            raw="".join(canonical(r)+"\n" for r in rows).encode()
            (directory/(kind+".jsonl")).write_bytes(raw)
            header["files"].append(dict(kind=kind,rows=len(rows),sha256=raw_digest(raw)))
        (directory/"manifest.json").write_text(canonical(header))
        m["exports"][role]=dict(source=role,pages=1,sha256=digest(header),through=n,count=n)
    source=root/"manifest.json"
    source.write_text(canonical(m))
    report=ingest(source,digest(m),root/"archive",1)
    snapshot,=(root/"archive").glob("*/1.json")
    raw="".join(canonical(e)+"\n" for e in recorded).encode()
    folder=root/"steps/1"
    folder.mkdir(parents=True)
    header=dict(scope,schema="task-steps/1",batchId="s1",pageNo=1,previousDigest=None,fromExclusive=0,
                throughInclusive=4,cutoff=m["cutoff"],exportedAt=m["cutoff"],rows=4,eventsDigest=raw_digest(raw))
    (folder/"manifest.json").write_text(canonical(header))
    (folder/"events.jsonl").write_bytes(raw)
    spec=dict(schema="task-value/1",snapshot=raw_digest(snapshot.read_bytes()),version=report["version"],
              definitionRevision="dev",observationSeconds=86400,finance=None,
              steps=dict(scope,pages=1,count=4,through=4,cutoff=m["cutoff"],sha256=digest(header)),
              handling=dict(source="staff",revision="staff-1",complete=True,cutoff=m["cutoff"],rows=[]))
    if stream_id:
        spec.update(delivery=dict(domain,cutoff=m["cutoff"],rows=[row]),
                    publication=dict(schema="task-publication/2",streamId=stream_id,batchRef="window-1",sequence=1,
                                     fromExclusive=0,throughInclusive=4,previousDigest="0"*64,
                                     archiveRef="fixture-1",pageDigests=[digest(header)]))
    path=root/"value.json"
    path.write_text(canonical(spec))
    return path,snapshot,digest(spec)


if __name__=="__main__":
    import shlex
    path,snapshot,pin=sample(Path(sys.argv[1]))
    print(shlex.join(["python3","-B","scripts/task_value.py",str(path),str(snapshot),"--pin",pin,"--project","1"]))
