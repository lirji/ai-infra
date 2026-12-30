"""冻结材料复核入口。只读导出，不执行模型、工具、训练或集群切换。"""
import argparse
from pathlib import Path
import time

from context_blocks import assemble
from ops_diagnosis import authorize,diagnose
from incident_trial import trial
from blind_review import seal, adjudicate
from evidence_origin import lineage
from agent_plan import inspect
from experiment_checks import collaboration, training, placement, recovery
from inference_review import KINDS
from field_trials import TRIALS
from knowledge_review import memory, paths, visual_trial
from quality_trial import review_trial
from prompt_experiment import experiment
from impact_replay import replay
from quality_review import failures, boundary_cases, paired, draft, cost_change
from refund_policy import compare, evaluate
from refund_delivery import deliver
from v9_evaluation import array, canonical, digest, fields, integer, require, token
from v9_readiness import digest as raw_digest, parse, read


def graph(args, grant, now):
    fields(args,"view seeds types at edges")
    v = args["view"]
    require(grant["view"]==v)
    # 必须在扇出和全局限额前剔除不可见关系，否则截断位会暴露无权节点。
    access = {kind:set(items) for kind,items in grant["visible"].items()}
    def allowed(kind,obj):
        return digest(obj) in access[kind]
    adj = {}
    at=integer(args["at"],0,now)
    types={token(k) for k in array(args["types"],10)}
    if "types" in grant:
        require(types<=set(grant["types"]))
    for edge in array(args["edges"],10000,0):
        if not allowed("edge",digest(edge)):
            continue
        if (edge["reviewState"]!="APPROVED" or edge["type"] not in types
                or not integer(edge["validFrom"])<=at<integer(edge["validTo"])
                or not allowed("node",edge["fromRef"]) or not allowed("node",edge["toRef"])
                or not allowed("source",(edge["sourceVersion"],edge["spanRef"]))):
            continue
        adj.setdefault(edge["fromRef"],{})[digest(edge)]=edge
    def adjacent(key,n):
        rows=adj.get(key,{})
        return [rows[k] for k in sorted(rows)[:n]]
    return paths(v,args["seeds"],args["types"],at,adjacent,allowed,lambda:grant["view"])


def refund(args, grant):
    fields(args,"order registry rounds")
    rounds = iter(array(args["rounds"],2,0))
    return evaluate(args["order"],args["registry"],lambda *_:next(rounds,[]),lambda:grant["view"],lambda:1)


def analyze(kind, data, grant, now, directory=None):
    if kind in TRIALS:
        return TRIALS[kind](data,grant["fieldPlan"])
    if kind=="task-capacity/1":
        from task_capacity import audit as capacity_audit
        return capacity_audit(data,grant["capacityPlan"])
    if kind=="placement/2":
        from experiment_checks import preview
        return preview(data,grant["placementPlan"],now)
    if kind=="task-portfolio":
        from task_portfolio import consolidate
        return consolidate(data,grant,directory.parent/"windows")
    if kind=="delivery-trace/2":
        from delivery_trace import verify_migration
        return verify_migration(data,grant["migrationApproval"],now)
    if kind=="delivery-trace/1":
        from delivery_trace import verify_trace
        return verify_trace(data,grant["traceApproval"],now)
    if kind=="delivery-audit":
        from delivery_audit import audit
        return audit(data,grant["acceptancePlan"],now)
    if kind=="site-roundtrip":
        from site_roundtrip import roundtrip
        return roundtrip(data,grant["roundtripPlan"])
    if kind=="page-trial":
        from evidence_search import page_trial
        return page_trial(data,grant["pageTrial"])
    if kind=="trace-trial":
        from evidence_search import trace_trial
        return trace_trial(data,grant["tracePlan"],now,graph)
    if kind=="training-trial":
        from training_trial import compare as compare_training
        return compare_training(data,grant,directory,now)
    if kind=="pool-fallback/1":
        from engine_trial import fallback
        return fallback(data,grant["fallbackPlan"],now)
    if kind=="pool-advice":
        from engine_trial import capacity
        return capacity(data,grant["capacityPlan"],now)
    if kind=="engine-trial":
        from engine_trial import compare as compare_engines
        return compare_engines(data,grant["enginePlan"])
    if kind=="claim-trial":
        from claim_trial import trial
        return trial(data,grant["verificationPlan"])
    if kind=="route-coverage/2":
        from route_audit import audit
        return audit(data,grant,now)
    if kind in KINDS:
        require(data["schema"]==kind)
        return KINDS[kind](data)
    if kind=="context-blocks":
        def measured(tokenizer,body):
            return grant["measurements"][tokenizer][raw_digest(body)]
        return assemble(data,lambda:grant["context"],measured,now)[0]
    if kind=="prompt-draft/1":
        from prompt_experiment import selected_draft
        return selected_draft(data,grant["templatePlan"])
    if kind=="prompt-experiment":
        return experiment(data,grant["templatePlan"])
    if kind=="quality-trial":
        return review_trial(data,grant["trialPlan"],grant["registry"])
    if kind=="blind-seal":
        fields(data,"samples")
        return seal(data["samples"],grant["policy"])
    if kind=="blind-votes":
        fields(data,"ballots")
        return adjudicate(data["ballots"],grant["registry"])
    if kind=="lineage":
        require(data["scope"]["purpose"]==grant["purpose"])
        return lineage(data,grant["lineage"],now)
    if kind=="refund":
        return refund(data,grant)
    if kind=="graph":
        return graph(data,grant,now)
    if kind=="memory":
        return memory(data,lambda:grant["memory"],now)
    if kind=="agent":
        fields(data,"plan checkpoint manifest events domain")
        return inspect(**data,now=now)
    if kind=="cost-change":
        fields(data,"base current")
        return cost_change(data["base"],data["current"],lambda:grant["billing"] is True)
    handlers={
        "impact":(compare,"plan observations"), "failures":(failures,"signals reviews"),
        "generate-dev":(boundary_cases,"rules"), "paired":(paired,"rows dev_families budget"),
        "draft":(draft,"parent candidate reviewers"), "visual":(visual_trial,"cases"),
        "collaboration":(collaboration,"plan rows"), "recovery":(recovery,"plan events"),
        "training":(training,"plan manifest results"), "placement":(placement,"request sites"),
    }
    handler, keys = handlers[kind]
    fields(data,keys)
    if kind=="paired":
        return paired(**data,plan=grant.get("samplePlan"))
    if kind=="training":
        require(data["plan"]["purpose"]==grant["purpose"])
        return training(**data,now=now,registration=grant.get("registration"),directory=directory)
    if kind=="placement":
        return handler(**data,now=now)
    return handler(**data)


def review(source, authorization, pin, project, clock=time.time):
    """独立授权登记绑定一次复核的输入摘要及范围。输出前再读，过期或变化时不返回明细。"""
    def current():
        raw = read(authorization)
        require(raw_digest(raw)==pin)
        grant = parse(raw)
        require(grant["schema"]=="review-grant/1" and grant["enabled"] is True)
        require(integer(grant["project"],1)==project and integer(grant["expires"])>clock())
        token(grant["purpose"])
        return grant
    grant=current()
    if grant["kind"]=="diagnosis/1":
        authorize(grant)
    if grant["kind"]=="incident-trial/1":
        require(grant["custodian"] is True and grant["ops"] is True and grant["billing"] is True)
    raw=read(source,32*1024**2)
    require(raw_digest(raw)==grant["inputDigest"])
    m=parse(raw)
    fields(m,"schema project kind purpose data")
    require(m["schema"]=="expansion-review/1" and integer(m["project"],1)==project)
    require(m["kind"]==grant["kind"] and m["purpose"]==grant["purpose"])
    if m["kind"]=="context-blocks":
        require(integer(grant["expires"])<=integer(grant["context"]["expires"]))
    if m["kind"]=="route-coverage/1":
        require(integer(m["data"]["project"],1)==project)
    if m["kind"]=="claim-sandbox/1":
        from claim_sandbox import execute
        result=execute(m["data"],current,lambda:int(clock()))
    elif m["kind"]=="training-custody/1":
        from training_custody import custody
        result=custody(m["data"],current,authorization.parent/"checkpoint",lambda:int(clock()))
    elif m["kind"]=="diagnosis/1":
        result=diagnose(m["data"],grant,current,clock())
    elif m["kind"]=="incident-trial/1":
        result=trial(m["data"],grant["trial"])
    elif m["kind"] in ("page-index/1","relation-index/1"):
        from evidence_index import pages,relations
        if m["kind"]=="page-index/1":
            result=pages(m["data"],lambda:current()["pageIndex"])
        else:
            result=relations(m["data"],lambda:current()["relationIndex"],int(clock()))
    elif m["kind"]=="page-search":
        from evidence_search import search
        result=search(m["data"],lambda:current()["pagePlan"])
    elif m["kind"]=="impact-replay":
        result=replay(m["data"],grant,current,clock)
    elif m["kind"]=="refund-delivery":
        # 只模拟受限接收方的摘要回执，不在离线复核中发送正文。
        result=deliver(m["data"],grant["approval"],lambda:current()["approval"],digest,
                       lambda:int((grant["expires"]-clock())*1000))
        result["mode"]="OFFLINE_REPLAY"
    else:
        result=analyze(m["kind"],m["data"],grant,int(clock()),authorization.parent/"checkpoint")
    current()
    status = result.get("decision") if type(result) is dict else None
    if m["kind"]=="agent":
        status=result["receiptAudit"]["decision"] if result["action"]=="COMPLETE" else "HOLD"
    if m["kind"]=="graph" and result["partial"]:
        status="HOLD"
    if m["kind"]=="refund" and result["action"]!="ANSWER":
        status="HOLD"
    return dict(schema="expansion-result/1",project=project,kind=m["kind"],inputDigest=grant["inputDigest"],
                releaseAllowed=False,decision=status or "REVIEW",result=result)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("input",type=Path)
    p.add_argument("--grant",type=Path,required=True)
    p.add_argument("--pin",required=True)
    p.add_argument("--project",type=int,required=True)
    args=p.parse_args()
    try:
        out=review(args.input,args.grant,args.pin,args.project)
        print(canonical(out))
    except (OSError,ValueError,TypeError,ArithmeticError,LookupError,AttributeError,RecursionError):
        print('{"decision":"HOLD","reason":"INVALID_OR_UNAUTHORIZED_EXPORT","releaseAllowed":false}')
        raise SystemExit(2)
    raise SystemExit(int(out["decision"]=="HOLD"))
