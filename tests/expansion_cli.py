"""统一命令必须按独立登记固定用途、输入及项目。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
sys.path.insert(0,"scripts")
from expansion_review import canonical,digest,review

with TemporaryDirectory() as tmp:
    root=Path(tmp)
    source,auth=root/"input.json",root/"grant.json"
    m=dict(schema="expansion-review/1",project=1,purpose="dev",kind="generate-dev",
           data=dict(rules=[dict(policy="returns",revision="v2",family="returns",days=14,approved=True)]))
    g=dict(schema="review-grant/1",project=1,purpose="dev",kind=m["kind"],enabled=True,
           inputDigest=digest(m),expires=4102444800)
    source.write_text(canonical(m))
    auth.write_text(canonical(g))
    def run(code):
        proc=subprocess.run(["scripts/nexus","review-export",str(source),"--grant",str(auth),"--pin",digest(g),"--project","1"],
                            capture_output=True,timeout=10)
        assert proc.returncode==code,(proc.returncode,proc.stderr)
        return json.loads(proc.stdout)
    result=run(0)
    assert not result["releaseAllowed"] and len(result["result"])==8
    try:review(source,auth,digest(g),1,iter([1,2,g["expires"]]).__next__)
    except ValueError:pass
    else:raise AssertionError("复核期间授权过期")
    source.write_text(canonical(dict(m,project=2)))
    assert run(2)["decision"]=="HOLD"
    source.write_text(canonical(m))
    auth.write_text(canonical(dict(g,enabled=False)))
    assert run(2)["decision"]=="HOLD"
print("PASS offline review CLI, digest and authorization change")

with TemporaryDirectory() as tmp:
    source,auth=Path(tmp)/"input.json",Path(tmp)/"grant.json"
    def submit(kind,data,code=0,**grant):
        m.update(kind=kind,data=data)
        g.update(kind=kind,inputDigest=digest(m),**grant)
        source.write_text(canonical(m))
        auth.write_text(canonical(g))
        return run(code).get("result")
    policy=dict(revision="r1",blindAfter=10,maxFamily=3,retired=[])
    first=dict(id="x",questionRef="q1",answerRef="secret",split="BLIND",at=12,origin="REAL",links=["order1"])
    second=dict(first,id="y",questionRef="q2",links=["order2"])
    bridge=dict(first,id="z",questionRef="q3",links=["order1","order2"])
    samples=[first,second,bridge]
    sealed=submit("blind-seal",dict(samples=samples),policy=policy)
    assert len(sealed["run"])==3 and sealed["families"]==1 and "secret" not in canonical(sealed)
    assert sealed==submit("blind-seal",dict(samples=samples[::-1]))
    for patch in [dict(at=1,split="DEV"),dict(origin="GENERATED"),dict(questionRef="secret")]:
        submit("blind-seal",dict(samples=[dict(first,**patch),second,bridge]),2)
    submit("blind-seal",dict(samples=samples),2,policy=dict(policy,retired=["order2"]))
    people=dict(a="one",b="two",c="three",d="curator")
    registry=dict(seal=sealed["seal"],people=people,excluded=["d"],
                  assignments=[dict(resultRef="r",reviewers=["a","b"],resolver="c")])
    a=dict(seal=sealed["seal"],resultRef="r",receipt="1",actor="a",stage="REVIEW",label="FAIL")
    b=dict(a,receipt="2",actor="b",label="PASS")
    c=dict(b,receipt="3",actor="c",stage="RESOLVE")
    def vote(rows,code=0,**changes):
        return submit("blind-votes",dict(ballots=rows),code,registry=dict(registry,**changes))
    assert vote([a,b],1)==dict(decision="HOLD",pending=1)
    assert vote([a,b,c])["labels"]=={"r":"PASS"}
    assert vote([a,dict(b,label="FAIL")])["labels"]=={"r":"FAIL"}
    for rows in ([a,c,b],[a,a],[a,b,dict(c,actor="b")],[dict(a,seal="wrong")],[dict(a,resultRef="other")]):
        vote(rows,2)
    vote([a,b,c],2,people=dict(people,b="ONE"))
    vote([a,b,c],2,people=dict(people,c="curator"))
    vote([a,dict(b,label="LEAK"),c],1)
print("PASS blind family isolation, aliases, ballot quorum and adjudication")

with TemporaryDirectory() as tmp:
    from impact_replay_cases import Replay
    source,auth=Path(tmp)/"input.json",Path(tmp)/"grant.json"
    data,authority=Replay.expanded("SANDBOX","UNKNOWN_REFERENCE")
    authority["replay"]["expires"]=4102444800
    params={k:authority[k] for k in ("impactPlan","replay","app","applicationRegression")}
    result=submit("impact-replay",data,1,**params)
    assert result["coverage"]["expanded"] and result["decision"]=="HOLD"
    assert result["cases"]["T04"]["verdict"]=="UNCHANGED"
    submit("impact-replay",data,2,app="another")
print("PASS application regression stays on hold and respects the independent app scope")

with TemporaryDirectory() as tmp:
    from ops_diagnosis_cases import sample,scope
    source,auth=Path(tmp)/"input.json",Path(tmp)/"grant.json"
    data=sample()
    result=submit("diagnosis/1",data,0,**scope(data,"LATENCY"))
    assert result["windows"]["current"]["slowest"]["durationUs"]==100
    submit("diagnosis/1",data,2,ops=False)
    submit("diagnosis/1",data,2,**dict(scope(data,"COST"),billing=False))
print("PASS diagnosis template, app and billing scope")

with TemporaryDirectory() as tmp:
    from incident_trial_cases import fixture
    source,auth=Path(tmp)/"input.json",Path(tmp)/"grant.json"
    data,plan=fixture()
    submit("incident-trial/1",data,2,ops=True,billing=True,custodian=False,trial=plan)
    result=submit("incident-trial/1",data,0,custodian=True)
    assert result["cases"]==30 and not result["stopRequired"]
print("PASS incident trial requires independent custody")

with TemporaryDirectory() as tmp:
    from evidence_index_cases import visual,fixture,register
    source,auth=Path(tmp)/"input.json",Path(tmp)/"grant.json"
    data,page=visual()
    assert submit("page-index/1",data,pageIndex=page)["region"]["page"]=="0"
    data,relations=fixture()
    register(data,relations)
    assert len(submit("relation-index/1",data,relationIndex=relations)["paths"])==4
print("PASS independent visual space and source manifests")
