"""用合成样本重放客服模型升级、成本与授权异常，不调用模型。"""
import pathlib,sys,uuid,copy
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"scripts"))
import json, tempfile
from business_gate import assess, assemble, retrieval

def fixture():
    report=dict(runId=str(uuid.uuid4()),mode="live",gate=dict(passed=True,regressions=[]))
    evidence=dict(runId=report["runId"])
    for revision,name in enumerate(("oracle","candidate"),1):
        model="mock-"+name
        data=evidence[name]=dict(project=1,revision=revision,model=model,events=[],usage=[])
        rows=[]
        report["gate"][name]=dict(totalCases=5,runs=1,passRate=1,averageScore=1,results=rows)
        for case in ("refund","policy","citation","order","missing"):
            trace=str(uuid.uuid4())
            rows.append(dict(id=case,passed=True,status=200,durationMs=100,workspaceTrace=trace))
            for _ in range(2 if case=="order" else 1):
                request=str(uuid.uuid4())
                data["events"].append(dict(operation="MODEL",status=200,trace=trace,inferenceRequest=request,nexusProject=1,revision=revision,deployment=model,tokens=14))
                data["usage"].append(dict(id=request,project=1,revision=revision,model=model,outcome="SUCCEEDED",first_ms=20,input_tokens=8,output_tokens=6,estimated_usd=.01/revision))
    return report,evidence
if __name__=="__main__":
    report,evidence=fixture()
    assert assess(report,evidence)["observations"]["candidate"]["calls"]==6
    with tempfile.TemporaryDirectory() as folder:
        manifest = dict(runId=report["runId"])
        for name in ("oracle", "candidate"):
            path = pathlib.Path(folder) / name
            path.mkdir()
            group = evidence[name]
            manifest[name] = {k: group[k] for k in ("project", "revision", "model")}
            for event in group["events"]:
                trace = event["trace"]
                (path/(trace + ".json")).write_text(json.dumps([e for e in group["events"] if e["trace"]==trace]))
            for row in group["usage"]:
                (path/(row["id"] + ".json")).write_text(json.dumps(dict(usage=[row])))
            manifest[name]["allowedSources"] = ["demo#0"]
            rows = [dict(id=r["id"],question=r["id"],relevantIds=["demo#0"],retrievedIds=["demo#0"])
                    for r in report["gate"][name]["results"]]
            for k in (3,5,8):
                (path/f"retrieval-{k}.json").write_text(json.dumps(dict(cases=len(rows),results=rows)))
        collected = assemble(report, manifest, pathlib.Path(folder))
        assert assess(report, collected) == assess(report, evidence)
        assert retrieval(report, collected, pathlib.Path(folder))["8"]["candidate"]["mrr"] == 1
        rows[0]["retrievedIds"].append("private#0")
        (path/"retrieval-5.json").write_text(json.dumps(dict(cases=len(rows),results=rows)))
        try:retrieval(report, collected, pathlib.Path(folder))
        except ValueError as error:assert "越界" in str(error)
        else:raise AssertionError("跨租户检索未阻断")
    for field,value in (("revision",1),("project",2),("input_tokens",None),("first_ms",40),("estimated_usd","NaN"),("outcome","UNKNOWN"),("estimated_usd",1)):
        broken=copy.deepcopy(evidence)
        broken["candidate"]["usage"][0][field]=value
        try:assess(report,broken)
        except ValueError:continue
        raise AssertionError(field)
    report["gate"]["candidate"]["results"][0]["passed"]=False
    try:assess(report,evidence)
    except ValueError:print("PASS 业务门禁、跨项目拒绝、未知用量与成本退化")
    else:raise AssertionError("质量退化")
