"""用合成样本重放客服模型升级、成本与授权异常，不调用模型。"""
import pathlib,sys,uuid,copy
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"scripts"))
import json, tempfile
from business_gate import assess, assemble, retrieval, replay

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
def verify_replay():
    """模拟结果只有独立回放可以读取，篡改来源、费用、答案或回执均拒绝。"""
    report, evidence = fixture()
    report.update(mode="sandbox", suiteName="nexus-customer")
    report["gate"]["agreement"] = 1
    try:
        assess(report, evidence)
    except ValueError as error:
        assert "实际双跑" in str(error)
    else:
        raise AssertionError("模拟报告进入发布门禁")

    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder)
        receipts = []
        questions = ["refund", "shipping", "policy", "hours", "delivery"]
        sources = ["nexus-" + case + ".md#0" for case in [*questions, "payment", "invoice", "address"]]
        for i, name in enumerate(("oracle", "candidate")):
            target = path / name
            target.mkdir()
            data = evidence[name]
            events = []
            rows = []
            for index, result in enumerate(report["gate"][name]["results"]):
                result.update(id=questions[index], responseSnippet=["7天","杭州","发票","周日","顺丰"][index]+f" [doc={sources[index]}]")
                event = next(e for e in data["events"] if e["trace"] == result["workspaceTrace"])
                event.update(deployment="gpt-4.1", nexusProject=11+i, revision=2+i)
                events.append(event)
                record = next(r for r in data["usage"] if r["id"] == event["inferenceRequest"])
                record.update(project=11+i, revision=2+i, model="gpt-4.1")
                receipts.append(record)
                rows.append(dict(id=result["id"], question=result["id"], relevantIds=[sources[index]]))
            (target/"events.json").write_text(json.dumps(events))
            for k in (3, 5, 8):
                for index, row in enumerate(rows):
                    row["retrievedIds"] = (sources[index:] + sources[:index])[:k]
                (target/f"retrieval-{k}.json").write_text(json.dumps(dict(cases=5, results=rows)))

        report["gate"]["candidate"]["results"][0]["durationMs"] = 400
        result = replay(report, receipts, path)
        candidate = result["observations"]["candidate"]
        assert candidate["firstCaseMs"] == candidate["p95Ms"] == 400 and candidate["remainingMaxMs"] == 100
        assert result["decision"] == "SANDBOX"
        assert result["observations"]["candidate"]["simulatedUsdPerSuccess"] == "0.000064"

        def rejected(rows, reason):
            try:
                replay(report, rows, path)
            except ValueError as error:
                assert reason in str(error), error
            else:
                raise AssertionError(reason)

        rejected(receipts[:-1], "条数")
        rejected(receipts[:-1]+[receipts[-2]], "重复账单")
        rejected(receipts[:-1]+[dict(receipts[-1], project=13)], "非回放")
        rejected(receipts[:-1]+[dict(receipts[-1], input_tokens=None)], "模拟计量")
        # 总量不变，输出计量增多仍应发现单价造成的费用上升。
        rejected(receipts[:-1]+[dict(receipts[-1], input_tokens=7, output_tokens=7)], "模拟费用")
        # 两组同时错引同一可见来源，一致率仍为 1，必须按各题的独立标注拒绝。
        for name in ("oracle", "candidate"):
            report["gate"][name]["results"][0]["responseSnippet"] = "测试答案 [doc=nexus-policy.md#0]"
        rejected(receipts, "引用错误")
        for name in ("oracle", "candidate"):
            report["gate"][name]["results"][0]["responseSnippet"] = "测试答案 [doc=nexus-refund.md#0]"
        rejected(receipts, "标注事实")
        for name in ("oracle", "candidate"):
            report["gate"][name]["results"][0]["responseSnippet"] = "7天 [doc=nexus-refund.md#0]"
        proof = path / "oracle" / "retrieval-8.json"
        rows[0]["retrievedIds"].pop()
        proof.write_text(json.dumps(dict(cases=5, results=rows)))
        rejected(receipts, "指定数量")
        rows[0]["retrievedIds"].append("nexus-archive.md#0")
        proof.write_text(json.dumps(dict(cases=5, results=rows)))
        rejected(receipts, "越界")
        report["gate"]["candidate"]["results"][0]["responseSnippet"] = "不同答案"
        rejected(receipts, "正文")


if __name__=="__main__":
    verify_replay()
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

if __name__=="__main__":
    import os
    from unittest.mock import patch
    from business_gate import capture
    report,evidence=fixture()
    calls=[]
    def query(base,path,headers):
        calls.append((base,path))
        if base=="control":
            assert headers["Authorization"]=="readonly"
            return dict(usage=[row for side in ("oracle","candidate") for row in evidence[side]["usage"]
                               if path.endswith(row["id"])])
        assert headers["Authorization"]==base
        return [event for event in evidence[base]["events"] if path.endswith(event["trace"])]
    with patch.dict(os.environ,NEXUS_ORACLE_URL="oracle",NEXUS_ORACLE_AUTH="oracle",
                    NEXUS_CANDIDATE_URL="candidate",NEXUS_CANDIDATE_AUTH="candidate",NEXUS_USAGE_AUTH="readonly"):
        assert assess(report,capture(report,evidence,"control",query))==assess(report,evidence)
        assert len(calls)==22

if __name__=="__main__":
    from business_gate import customer_facts
    allowed=["nexus-customer-source.md#0"]
    rows=[dict(id=key,responseSnippet=value+" [doc=nexus-customer-source.md#0]") for key,value in
          zip(("refund","shipping","policy","hours","delivery"),("7天","杭州","发票","周日","顺丰"))]
    assert customer_facts(rows,allowed)==1
    for answer in ("17天","无法回答","7天，不是7天","{}", "7天 [doc=nexus-policy.md#0]"):
        try:
            customer_facts([dict(rows[0],responseSnippet=answer+" [doc=nexus-customer-source.md#0]"),*rows[1:]],allowed)
        except ValueError:
            continue
        raise AssertionError("错误、拒答或格式不符合约的回答被接受")
    print("PASS 业务短答、独立事实、引用、拒答及非法格式")
