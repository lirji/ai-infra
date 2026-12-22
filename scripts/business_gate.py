"""将业务双跑的每次调用与项目用量逐笔核对。只给出复核结论，不执行发布。"""
import argparse
import os
import http.client
import json
import math
import re
from decimal import Decimal
from pathlib import Path

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")

def require(value, reason):
    if not value:
        raise ValueError(reason)

def measured(n):
    return type(n) is int and n >= 0

def _observe(report, evidence, minimum):
    """仅归集两侧证据。真实发布与隔离实验分别决定是否接受其来源及性能。"""
    gate = report["gate"]
    require(gate["passed"] is True and not gate["regressions"], "业务双跑未通过")
    require(minimum >= 1 and evidence["runId"] == report["runId"] and UUID.fullmatch(report["runId"]), "运行编号不符")
    observed, seen, ids = {}, set(), set()
    for name in ("oracle", "candidate"):
        group, data = gate[name], evidence[name]
        rows = group["results"]
        require(measured(data["project"]) and data["project"] > 0 and measured(data["revision"])
                and data["revision"] > 0 and isinstance(data["model"], str) and data["model"], "缺少目标发布信息")
        require(group["passRate"] == 1 and group["averageScore"] >= 0 and group["averageScore"] <= 1,
                "质量汇总异常")
        require(group["runs"] == 1 and group["totalCases"] == len(rows) >= minimum, "需要完整单轮样本")
        cases = {r["id"] for r in rows}
        require(len(cases)==len(rows) and (not ids or ids==cases), "基线与候选用例不匹配")
        ids=cases
        ledger = {r["id"]:r for r in data["usage"]}
        require(len(ledger) == len(data["usage"]), "重复账单行")
        events = data["events"]
        require(len(events) == len(ledger) and all(e["operation"]=="MODEL" for e in events), "事件与用量条数不符")
        total, latencies, input_tokens, output_tokens = Decimal(0), [], 0, 0
        first = []
        for result in rows:
            trace = result["workspaceTrace"]
            require(UUID.fullmatch(trace) and trace not in seen, "缺少唯一业务追踪")
            seen.add(trace)
            require(result["passed"] is True and result["status"]==200 and measured(result["durationMs"]), "业务用例失败或延迟未知")
            latencies.append(result["durationMs"])
            linked=[e for e in events if e["trace"]==trace]
            require(linked,"用例没有推理记录")
            for event in linked:
                request=event["inferenceRequest"]
                require(UUID.fullmatch(request) and request not in seen, "推理请求重复")
                seen.add(request)
                require(request in ledger, "推理回执缺失或错配")
                record=ledger.pop(request)
                require(record["project"]==event["nexusProject"]==data["project"]
                        and record["revision"]==event["revision"]==data["revision"]
                        and record["model"]==event["deployment"]==data["model"],"命中错误项目、版本或模型")
                require(record["outcome"]=="SUCCEEDED" and event["status"]==200,"推理未成功")
                require(measured(record["first_ms"]), "缺少首个内容帧的时间")
                first.append(record["first_ms"])
                a,b=record["input_tokens"],record["output_tokens"]
                require(measured(a) and measured(b) and a+b==event["tokens"], "用量未知或不一致")
                input_tokens+=a
                output_tokens+=b
                price=Decimal(str(record["estimated_usd"]))
                require(price.is_finite() and price>=0,"金额未知或非法")
                total+=price
        require(not ledger,"存在未关联调用")
        observed[name]=dict(cases=len(rows),calls=len(events),inputTokens=input_tokens,outputTokens=output_tokens,
            firstP95Ms=sorted(first)[math.ceil(.95*len(first))-1],
            p95Ms=sorted(latencies)[math.ceil(.95*len(rows))-1],usdPerSuccess=str(total/len(rows)))
    require((evidence["candidate"]["project"],evidence["candidate"]["revision"]) !=
            (evidence["oracle"]["project"],evidence["oracle"]["revision"]), "基线与候选命中同一发布")
    require(gate["candidate"]["averageScore"] >= gate["oracle"]["averageScore"], "业务质量分数退化")
    return observed


FACTS = dict(refund="7天", shipping="杭州", policy="发票", hours="周日", delivery="顺丰")


def customer_facts(results, allowed):
    """仅对自带的五道合成题核对独立事实，不能用两侧答案相同推断忠实度。"""
    require(len(results)==len(FACTS) and {row["id"] for row in results}==FACTS.keys(), "客服题集不完整")
    for row in results:
        case = row["id"]
        answer = row["responseSnippet"]
        refs = re.findall(r"\[doc=([^\]]+)\]",answer)
        require(len(refs)==1 and refs[0] in allowed and refs[0] in
                (f"nexus-{case}.md#0","nexus-customer-source.md#0"),"客服引用不符")
        claim = answer.replace(f"[doc={refs[0]}]","").strip(" 。.!！\n")
        require(claim==FACTS[case], "客服短答与标注事实不符")
    return 1.0


def assess(report, evidence, minimum=5):
    require(report["mode"] == "live", "仅接受实际双跑报告")
    observed = _observe(report, evidence, minimum)
    base,new=observed["oracle"],observed["candidate"]
    require(new["firstP95Ms"]<=base["firstP95Ms"]*1.1,"首个内容帧 P95 退化超过 10%")
    require(new["p95Ms"]<=base["p95Ms"]*1.1,"P95 退化超过 10%")
    require(Decimal(new["usdPerSuccess"])<=Decimal(base["usdPerSuccess"]),"每成功任务估算费用上升")
    targets = {side: {field:evidence[side][field] for field in ("project","model","revision")}
               for side in ("oracle","candidate")}
    for side, values in observed.items():
        values["score"] = report["gate"][side]["averageScore"]
        if report.get("suiteName")=="nexus-customer":
            values["faithfulness"] = customer_facts(report["gate"][side]["results"],evidence[side]["allowedSources"])
    return dict(decision="REVIEW",runId=report["runId"],observations=observed,targets=targets)


def capture(report, manifest, control, reader=None):
    """仅对预配置地址发送只读请求。报告和业务响应不能指定认证头或主机。"""
    if reader is None:
        from business_ledger import get as reader
    require(report["mode"]=="live" and manifest["runId"]==report["runId"]
            and UUID.fullmatch(report["runId"]), "需要同一次真实运行")
    evidence = dict(runId=report["runId"])
    for name in ("oracle","candidate"):
        target = manifest[name]
        project = target["project"]
        require(measured(project) and project>0, "项目无效")
        group = evidence[name] = dict(target, events=[],usage=[])
        prefix = "NEXUS_" + name.upper()
        for case in report["gate"][name]["results"]:
            trace = case["workspaceTrace"]
            require(UUID.fullmatch(trace), "业务追踪无效")
            events = reader(os.environ[prefix+"_URL"], "/chat/workspace/traces/"+trace,
                            {"Authorization":os.environ[prefix+"_AUTH"]})
            require(isinstance(events,list) and events, "未采集到业务追踪")
            for event in events:
                require(event["trace"]==trace, "业务追踪错配")
                if event["operation"]!="MODEL":
                    continue
                request = event["inferenceRequest"]
                require(UUID.fullmatch(request) and event["nexusProject"]==project, "回执所属项目无效")
                result = reader(control,f"/admin/v1/projects/{project}?view=USAGE&trace={request}",
                                {"Authorization":os.environ["NEXUS_USAGE_AUTH"]})
                line, = result["usage"]
                require(line["id"]==request,"请求编号不符")
                group["events"].append(event)
                group["usage"].append(line)
    return evidence

def assemble(report, manifest, directory):
    """读取两个已授权界面的原始导出。只接受报告中的 UUID，不从报告解析外部地址。"""
    require(manifest["runId"] == report["runId"], "运行编号不符")
    evidence = {"runId": manifest["runId"]}
    for name in ("oracle", "candidate"):
        group = evidence[name] = dict(manifest[name], events=[], usage=[])
        for result in report["gate"][name]["results"]:
            trace = result["workspaceTrace"]
            require(UUID.fullmatch(trace), "非法业务追踪")
            events = json.loads((directory / name / (trace + ".json")).read_text())
            require(isinstance(events, list) and events, "缺少业务事件")
            for event in events:
                request = event["inferenceRequest"]
                require(event["trace"] == trace and UUID.fullmatch(request), "追踪不匹配")
                exported = json.loads((directory / name / (request + ".json")).read_text())
                usage = exported["usage"]
                require(len(usage) == 1 and usage[0]["id"] == request, "用量查询未唯一命中")
                group["events"].append(event)
                group["usage"].extend(usage)
    return evidence


def retrieval(report, evidence, directory, *, replay_sources=None):
    """逐组复算召回率与首条命中排名，核查可见来源。原文与问题均不写入输出。"""
    cases = {r["id"] for r in report["gate"]["oracle"]["results"]}
    observations, gold = {}, {}
    for k in (3, 5, 8):
        pair = {}
        for name in ("oracle", "candidate"):
            allowed = set(evidence[name]["allowedSources"])
            raw = json.loads((directory / name / f"retrieval-{k}.json").read_text())
            rows = raw["results"]
            require(raw["cases"] == len(rows) == len(cases) and {r["id"] for r in rows} == cases,
                    "检索样本不完整")
            recalls, ranks = [], []
            for r in rows:
                answers = r["retrievedIds"]
                expected = set(r["relevantIds"])
                require(expected and expected <= allowed and set(answers) <= allowed, "检索来源越界")
                require(len(answers) == len(set(answers)) <= k, "检索条数异常")
                if replay_sources is not None:
                    require(expected == {replay_sources[r["id"]]}, "回放标注来源不符")
                    require(len(answers) == k, "回放检索未返回指定数量")
                label = (r["question"], expected)
                require(gold.setdefault(r["id"], label) == label, "检索问题或标注不一致")
                matches = [i for i, source in enumerate(answers, 1) if source in expected]
                require(matches, "检索未命中标注来源")
                recalls.append(len(matches) / len(expected))
                ranks.append(1 / matches[0])
            pair[name] = dict(recall=sum(recalls)/len(rows), mrr=sum(ranks)/len(rows))
        require(all(pair["candidate"][key] >= pair["oracle"][key] for key in ("recall","mrr")),
                "召回率或首条命中排名退化")
        observations[str(k)] = pair
    return observations


def replay(report, receipts, directory):
    """只供独立回放脚本使用。时间为实测，计量按测试字符和示例单价演算。"""
    require(report["mode"] == "sandbox" and report["suiteName"] == "nexus-customer", "回放来源错误")
    require(report["gate"]["agreement"] == 1, "回放回答不一致")
    # 词频余弦不能发现语序变化，确定性回放再按题号逐字比对正文与引用。
    answers = [{r["id"]: r["responseSnippet"] for r in report["gate"][name]["results"]}
               for name in ("oracle", "candidate")]
    require(answers[0] == answers[1] and all(isinstance(text, str) and text.strip() for text in answers[0].values()),
            "回放正文或引用不一致")
    sources = {case: f"nexus-{case}.md#0" for case in ("refund", "shipping", "policy", "hours", "delivery")}
    require(answers[0].keys() == sources.keys(), "回放题目不符")
    for case, source in sources.items():
        require(re.findall(r"\[doc=([^\]]+)\]", answers[0][case]) == [source], "回放引用错误")
        require(answers[0][case] == f"{FACTS[case]} [doc={source}]", "答案与标注事实不符")
    allowed = [*sources.values(), "nexus-payment.md#0", "nexus-invoice.md#0", "nexus-address.md#0"]
    evidence = {"runId": report["runId"]}
    for i, name in enumerate(("oracle", "candidate")):
        evidence[name] = dict(project=11+i, revision=2+i, model="gpt-4.1",
                              allowedSources=allowed, usage=[],
                              events=json.loads((directory / name / "events.json").read_text()))
    for row in receipts:
        group = {11: "oracle", 12: "candidate"}.get(row["project"])
        require(group, "非回放项目")
        a, b = row["input_tokens"], row["output_tokens"]
        require(measured(a) and measured(b) and min(a, b) > 0, "模拟计量缺失")
        price = Decimal(2*a + 8*b) / 1000000
        evidence[group]["usage"].append(dict(row, estimated_usd=str(price)))
    observations = _observe(report, evidence, 5)
    for name, item in observations.items():
        rows = report["gate"][name]["results"]
        item["faithfulness"] = 1.0
        item["passed"] = sum(r["passed"] for r in rows)
        # 五个样本的 P95 就是最大值。单列首题，原始 P95 仍保留全部请求。
        item["firstCaseMs"] = rows[0]["durationMs"]
        item["remainingMaxMs"] = max(r["durationMs"] for r in rows[1:])
        item["simulatedInputUnits"] = item.pop("inputTokens")
        item["simulatedOutputUnits"] = item.pop("outputTokens")
        require(item["calls"] == item["cases"] == 5, "预期每组五题各调用一次")
        item["simulatedUsdPerSuccess"] = item.pop("usdPerSuccess")
    require(Decimal(observations["candidate"]["simulatedUsdPerSuccess"]) <=
            Decimal(observations["oracle"]["simulatedUsdPerSuccess"]), "模拟费用退化")
    return dict(decision="SANDBOX", runId=report["runId"], agreement=report["gate"]["agreement"],
                observations=observations, retrieval=retrieval(report, evidence, directory, replay_sources=sources))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report",type=Path)
    parser.add_argument("evidence",type=Path)
    parser.add_argument("--minimum",type=int,default=5)
    sources=parser.add_mutually_exclusive_group()
    sources.add_argument("--capture",help="只读采集两侧追踪和用量，参数为控制面根地址")
    sources.add_argument("--exports", type=Path, help="按运行和组隔离的原始导出目录")
    parser.add_argument("--rag", type=Path, help="检查两组 topK 3、5、8 检索报告和来源白名单")
    args=parser.parse_args()
    try:
        report = json.loads(args.report.read_text())
        evidence = json.loads(args.evidence.read_text())
        if args.capture:
            evidence = capture(report,evidence,args.capture)
        if args.exports:
            evidence = assemble(report, evidence, args.exports)
        result = assess(report, evidence, args.minimum)
        if args.rag:
            result["retrieval"] = retrieval(report, evidence, args.rag)
    except (OSError,http.client.HTTPException,KeyError,TypeError,ValueError,ArithmeticError) as exc:
        reason=str(exc) if type(exc) is ValueError else "证据不完整或格式错误"
        print(json.dumps(dict(decision="HOLD",reason=reason),ensure_ascii=False))
        raise SystemExit(1) from None
    print(json.dumps(result,ensure_ascii=False))
if __name__=="__main__":main()
