"""按冻结的来源依赖检查反馈回流、盲题污染和撤销传播，拒绝不完整关系。"""
from collections import defaultdict, deque
from v9_evaluation import array, fields, integer, require, token

PURPOSES = {"DEV","BLIND","TRAIN","POLICY"}
KINDS = {"ORIGINAL","MODEL","REVIEW","DERIVED"}


def lineage(data, grant, now):
    """不传输原文。每条记录的用途受全部祖先约束，人工采纳不能洗去模型来源。"""
    fields(data,"scope generation nodes uses")
    fields(grant,"scope generation revoked exposedFamilies")
    fields(data["scope"],"tenant app purpose")
    for value in data["scope"].values():
        token(value)
    require(data["scope"]==grant["scope"] and integer(data["generation"],1)==integer(grant["generation"],1))
    revoked = {token(v) for v in array(grant["revoked"],10000,0)}
    exposed = {token(v) for v in array(grant["exposedFamilies"],10000,0)}
    nodes, parents, children = {}, {}, defaultdict(list)
    for row in array(data["nodes"],10000):
        fields(row,"ref family kind parents rights expires")
        key = token(row["ref"])
        require(key not in nodes and row["kind"] in KINDS)
        token(row["family"])
        integer(row["expires"])
        rights = {token(v) for v in array(row["rights"],4,0)}
        require(rights <= PURPOSES)
        deps = [token(v) for v in array(row["parents"],64,0)]
        require(len(deps)==len(set(deps)))
        require((row["kind"]=="ORIGINAL") == (not deps))
        nodes[key] = row
        parents[key] = len(deps)
        for dep in deps:
            children[dep].append(key)
    require(children.keys()<=nodes.keys())
    uses, families = set(), defaultdict(set)
    for item in array(data["uses"],10000):
        fields(item,"ref role")
        key, role = token(item["ref"]), token(item["role"])
        require(key in nodes and role in PURPOSES and (key,role) not in uses)
        uses.add((key,role))
        families[nodes[key]["family"]].add(role)

    # 从用途反向传播，避免派生记录换家族号后将同一原件同时用于调参和盲测。
    ready = deque(k for k in nodes if not parents[k])
    order = []
    while ready:
        key = ready.popleft()
        order.append(key)
        for child in children[key]:
            parents[child] -= 1
            if parents[child]==0:
                ready.append(child)
    require(len(order)==len(nodes))
    downstream = defaultdict(set)
    for key,role in uses:
        downstream[key].add(role)
    for key in reversed(order):
        families[nodes[key]["family"]].update(downstream[key])
        for parent in nodes[key]["parents"]:
            downstream[parent].update(downstream[key])
    blocked, denied = {}, defaultdict(set)
    synthetic = set()
    for key in order:
        node = nodes[key]
        reason = set()
        if key in revoked or node["expires"]<=now:
            reason.add("REVOKED_OR_EXPIRED")
        family = node["family"]
        if "BLIND" in families[family] and (family in exposed or families[family] & {"DEV","TRAIN"}):
            reason.add("FAMILY_LEAK")
        if node["kind"]=="MODEL":
            synthetic.add(key)
            denied[key].update(("POLICY","BLIND"))
        denied[key].update(PURPOSES-set(node["rights"]))
        for dep in node["parents"]:
            denied[key].update(denied[dep])
            reason.update(blocked[dep])
            if dep in synthetic:
                synthetic.add(key)
        blocked[key] = reason
    findings = []
    for key,role in sorted(uses):
        reasons = set(blocked[key])
        if role=="TRAIN" and key in synthetic:
            reasons.add("INDEPENDENT_SUPPORT_REQUIRED")
        if role in denied[key]:
            reasons.add("ORIGIN_OR_RIGHTS")
        if reasons:
            findings.append(dict(ref=key,role=role,reasons=sorted(reasons)))
    return dict(decision="HOLD" if findings else "REVIEW",checked=len(uses),
                findings=findings,isolated=sorted(k for k,v in blocked.items() if v),
                trainingAllowed=False,publicationAllowed=False)
