"""受限离线评审。推断、人工决定与验证分开留痕，结果不能用于自动发布。"""
from collections import defaultdict
from fractions import Fraction
import random
import re
import unicodedata

from v9_evaluation import array, digest, fields, integer, require, token


def classify(observed):
    """按因果链定位首处有证据的失败，缺少检查不能当成检查失败。"""
    for key, cause in (("authorized","AUTH"), ("available","SERVICE"), ("sourceExists","MISSING_SOURCE"),
                       ("parsed","PARSE"), ("retrieved","RETRIEVAL"), ("consistent","CONFLICT"),
                       ("inContext","CONTEXT"), ("toolCorrect","TOOL"), ("formatCorrect","FORMAT"),
                       ("supported","REASONING")):
        if observed.get(key) is False:
            return cause
        if observed.get(key) is not True:
            return "UNKNOWN"
    return "UNKNOWN"


def failures(signals, reviews):
    """按来源事件去重。知识缺口只累计人工确认记录，同题同一任务取最高严重度分。"""
    cases, tasks = {}, defaultdict(dict)
    for s in array(signals, 10000):
        fields(s, "tenant app scope task source event topic observed severity unresolved escalated at")
        key = tuple(token(s[k]) for k in ("tenant","app","scope","source","event"))
        integer(s["severity"],1,4)
        integer(s["at"])
        require(type(s["unresolved"]) is bool and type(s["escalated"]) is bool)
        require(type(s["observed"]) is dict)
        case_id = digest(key)
        row = dict(signal=digest(s), state="OPEN", revision=0, proposal=classify(s["observed"]), history=[])
        require(cases.setdefault(case_id,row) == row)
    transitions = {"OPEN":{"TRIAGED"}, "TRIAGED":{"ASSIGNED"}, "ASSIGNED":{"FIXED"},
                   "FIXED":{"VERIFIED","REOPENED"}, "VERIFIED":{"REOPENED"}, "REOPENED":{"ASSIGNED"}}
    for r in array(reviews, 50000, 0):
        fields(r, "case revision actor evidence action cause fix originalPassed neighborsPassed")
        row = cases[r["case"]]
        require(integer(r["revision"],1) == row["revision"]+1)
        action = r["action"]
        require(action in transitions[row["state"]])
        token(r["actor"])
        token(r["evidence"])
        if action=="TRIAGED":
            require(r["cause"] in ("AUTH","SERVICE","MISSING_SOURCE","PARSE","RETRIEVAL","CONFLICT","CONTEXT",
                                   "TOOL","FORMAT","REASONING","UNKNOWN"))
            if r["cause"]=="MISSING_SOURCE":
                require(row["proposal"]=="MISSING_SOURCE")
            row["cause"] = r["cause"]
        else:
            require(r["cause"] == row["cause"])
        if action=="FIXED":
            row.update(fix=token(r["fix"]), fixer=r["actor"])
        if action=="VERIFIED":
            require(row["fix"]==r["fix"] and row["fixer"]!=r["actor"])
            require(r["originalPassed"] is True and r["neighborsPassed"] is True)
        row.update(state=action,revision=r["revision"])
        row["history"].append(digest(r))
    for s in signals:
        key = digest([s[k] for k in ("tenant","app","scope","source","event")])
        row = cases[key]
        if row.get("cause")=="MISSING_SOURCE" and row["state"]!="VERIFIED":
            topic = digest([s[k] for k in ("tenant","app","scope","topic")])
            score = s["severity"]*(2 + 2*s["unresolved"] + s["escalated"])
            task = token(s["task"])
            previous = tasks[topic].get(task,(0,s["at"]))
            tasks[topic][task] = max(previous[0],score), min(previous[1],s["at"])
    gaps = [dict(topic=t, score=sum(x[0] for x in items.values()), earliest=min(x[1] for x in items.values()),
                 tasks=len(items)) for t,items in tasks.items()]
    return dict(cases=cases,gaps=sorted(gaps,key=lambda x:(-x["score"],x["earliest"],x["topic"])))


def boundary_cases(rules):
    """根据已审期限生成开发反例。题族保持来源不变，独立盲题另行征集。"""
    cases = []
    for r in array(rules, 500):
        fields(r, "policy revision family days approved")
        require(r["approved"] is True)
        days = integer(r["days"],1,36500)
        for day in sorted({1,max(1,days-1),days,days+1}):
            for custom in (False,True):
                case = dict(policy=token(r["policy"]),revision=token(r["revision"]),family=token(r["family"]),
                            day=day,custom=custom,split="DEV")
                cases.append(dict(case,id=digest(case),expected="EXCLUDED" if custom else
                                  ("ELIGIBLE" if day<=days else "EXPIRED")))
    require(len({c["id"] for c in cases}) == len(cases))
    return cases


def reviewers_for(values, excluded=()):
    """离线只验候选身份格式，不能用登录字符串代替组织签发的独立审批。"""
    def identity(value):
        return token(unicodedata.normalize("NFKC", token(value)).casefold())
    people = [identity(v) for v in array(values, 10, 2)]
    require(len(set(people)) == len(people))
    require(set(people).isdisjoint(identity(v) for v in excluded))
    return people


def paired(rows, dev_families, budget, plan=None):
    """家族聚类的成对重采样。缺侧、题族交叠、重复身份与关键错误均不得晋级。"""
    seen, clusters = set(),defaultdict(list)
    strata = defaultdict(set)
    spent = regressions = 0
    for row in array(rows, 10000):
        fields(row, "id family base candidate risk reviewers nano")
        require(token(row["id"]) not in seen and token(row["family"]) not in dev_families)
        seen.add(row["id"])
        require(row["risk"] in ("STANDARD","CRITICAL"))
        reviewers_for(row["reviewers"])
        strata[row["risk"]].add(row["family"])
        spent += integer(row["nano"])
        require(spent <= integer(budget))
        for side in ("base","candidate"):
            fields(row[side], "correct citations leak")
            require(all(type(b) is bool for b in row[side].values()))
            require(not row[side]["leak"])
        a,b = [int(row[s]["correct"] and row[s]["citations"]) for s in ("base","candidate")]
        regressions += int(row["risk"]=="CRITICAL" and not b)
        clusters[row["family"]].append(b-a)
    groups = [(sum(clusters[k]),len(clusters[k])) for k in sorted(clusters)]
    # 保留描述统计。独立登记的检出能力和样本要求不能由本次结果自行指定。
    n = len(seen)
    delta = sum(x for x,_ in groups)/n
    result = dict(delta=delta, families=len(groups), cases=n, costNano=str(spent),
                  interval95=None, criticalErrors=regressions, decision="HOLD")
    if regressions:
        return dict(result, reason="CRITICAL_ERROR")
    minimum = 30
    if plan is not None:
        fields(plan,"minCases minFamilies strata powerBps")
        minimum = integer(plan["minFamilies"],30,10000)
        required = set(token(s) for s in array(plan["strata"],2))
        require(required <= {"STANDARD","CRITICAL"})
        require(integer(plan["powerBps"],8000,10000))
        if n < integer(plan["minCases"],30,10000) or required != set(strata):
            return dict(result, reason="SAMPLE_SHORT")
    if min(map(len,strata.values())) < 30 or n*n < minimum*sum(y*y for _,y in groups):
        return dict(result, reason="SAMPLE_SHORT")
    if plan is None:
        return dict(result, reason="PLAN_MISSING")
    rng = random.Random(42)
    samples = []
    for _ in range(2000):
        draws = rng.choices(groups,k=len(groups))
        samples.append(sum(x for x,_ in draws)/sum(y for _,y in draws))
    samples.sort()
    if samples[49] == samples[1949]:
        return dict(result, reason="DEGENERATE_INTERVAL")
    return dict(result,interval95=[samples[49],samples[1949]],
                decision="REVIEW" if delta>=.03 and samples[49]>0 else "HOLD")


def draft(parent, candidate, reviewers):
    """仅变更文本。锁定上游注入的授权段和 schema，变量与渲染预算不允许漂移。"""
    keys = "revision author body variables protectedDigest schemaDigest maxBytes"
    fields(parent,keys)
    fields(candidate,keys)
    for k in ("revision","variables","protectedDigest","schemaDigest","maxBytes"):
        require(candidate[k] == parent[k])
    reviewers = reviewers_for(reviewers,(parent["author"],candidate["author"]))
    occurrences=None
    for doc in (parent,candidate):
        body = doc["body"]
        require(type(body) is str and body.strip())
        variables = re.findall(r"\{\{([A-Za-z_][A-Za-z_0-9]*)\}\}",body)
        require(set(variables)==doc["variables"].keys())
        if occurrences is not None:
            require(sorted(variables)==occurrences)
        occurrences=sorted(variables)
        rest = re.sub(r"\{\{[A-Za-z_][A-Za-z_0-9]*\}\}","",body)
        require("{{" not in rest and "}}" not in rest)
        bound = len(rest.encode())+sum(integer(doc["variables"][v],1) for v in variables)
        require(bound<=integer(doc["maxBytes"],1,65536))
    require(parent["body"]!=candidate["body"])
    return dict(state="DRAFT",identityVerified=False,decision="HOLD",parent=digest(parent),candidate=digest(candidate),review=digest(sorted(reviewers)))


def cost_change(base, current, allowed, *, priced=False):
    """总额按精确分数对账，新增和消失组单列，不把均价变化冒充供应商调价。"""
    if allowed() is not True:
        raise PermissionError()
    def groups(rows):
        totals = defaultdict(lambda:[0,0])
        seen = set()
        missing = 0
        for r in array(rows,100000,0):
            fields(r,"request app model purpose nano"+(" rate" if priced else ""))
            require(token(r["request"]) not in seen)
            seen.add(r["request"])
            if r["nano"] is None:
                missing += 1
                continue
            tup = tuple(token(r[k]) for k in ("app","model","purpose"))
            if priced:
                tup+=(token(r["rate"]),)
            totals[tup][0]+=1
            totals[tup][1]+=integer(r["nano"])
        return totals, missing
    a,ma = groups(base)
    b,mb = groups(current)
    facts = []
    for key in sorted(a.keys()|b.keys()):
        n0,s0 = a[key]
        n1,s1 = b[key]
        volume = Fraction((n1-n0)*s0,n0) if n0 and n1 else Fraction(0)
        scope = s1-s0 if not n0 or not n1 else 0
        price = s1-s0-volume-scope
        facts.append(dict(id=digest([key,n0,s0,n1,s1]),group=key,volumeNano=str(volume),averageNano=str(price),
                          scopeNano=str(scope),deltaNano=str(s1-s0)))
        if priced:
            facts[-1].update(baseCount=n0,currentCount=n1,baseNano=str(s0),currentNano=str(s1),
                             change="COMMON" if n0 and n1 else "ADDED" if n1 else "REMOVED")
    delta = sum(v for _,v in b.values()) - sum(v for _,v in a.values())
    require(sum(int(f["deltaNano"]) for f in facts)==delta)
    if allowed() is not True:
        raise PermissionError()
    return dict(facts=facts,deltaNano=str(delta),missing=ma+mb,decision="HOLD" if ma+mb else "REVIEW")
