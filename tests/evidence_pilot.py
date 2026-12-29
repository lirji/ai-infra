"""合成片段验证限次补检、授权与图文复核。"""
import sys
sys.path.insert(0,"scripts")
from evidence_pilot import decide, pages, overlap, visual_ready

q=dict(intent="RETURN_ELIGIBILITY",view="tenant:doc:1:fence7",tokenBudget=20,maxCandidates=5,
       missingUserFacts=[],policyVersion="p:1",remainingMs=lambda:10)
a=dict(view=q["view"],allowed=True,policyVersion="p:1",tokens=10,verified=True,degraded=False,
       group="a",facts=dict(category="clothing",deadline="7 days"))
b=dict(a,group="b",facts=dict(opened_exception="excluded"))
def check(rows,action,view=None,**change):
    calls=[]
    def search(v,fields,limit,budget):
        calls.append(fields)
        return rows[len(calls)-1]
    result=decide(dict(q,**change),search,view or (lambda:q["view"]))
    assert result["action"]==action and len(calls)<=2,result
    if action!="ANSWER":assert not result["evidenceGroups"]
    return calls
assert check([[a],[b]],"ANSWER")[1]==("opened_exception",)
check([[a],[dict(b,policyVersion="p:2")]],"NO_ANSWER")
check([[a],[dict(b,allowed=False)]],"DENY")
check([[a,b]],"DENY",iter([q["view"],"revoked"]).__next__)
check([[a],[dict(b,facts={"deadline":"8 days"})]],"HANDOFF")
check([[a],[b]],"NO_ANSWER",tokenBudget=10)
check([],"NO_ANSWER",remainingMs=lambda:0)
check([],"CLARIFY",missingUserFacts=["type"])
check([[dict(a,facts={"amount":"10","exception":"none"})],[dict(b,facts={"unit":"USD"})]],"NO_ANSWER",intent="REFUND_AMOUNT")
page=dict(partition="p",doc="d",version=2,page=1,digest="hash",box=(0,0,1,1),allowed=True,rotation=0)
visible={("p","d",2,1):"hash"}
assert len(pages([page,page],[page],visible,lambda key:page))==1
for change in (dict(page=2),dict(digest="expired"),dict(rotation=90),dict(allowed=False),dict(version=1)):
    assert not pages([page],[page],visible,lambda key:dict(page,**change))
assert overlap(page["box"],(0,0,.5,.5))==.25 and overlap((0,0,.1,.1),(.2,.2,.3,.3))==0
cases=[dict(case=str(i),reviewer=name,cause="LAYOUT_LOSS") for i in range(30) for name in ("a","b")]
assert visual_ready(cases) and not visual_ready(cases[:-1]*2)
print("PASS evidence budget, conflict, revocation, wrong page, region and independent review")
