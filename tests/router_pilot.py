"""合成配对样本与冻结分组。不同分组之间不得复用题族。"""
import sys,uuid
sys.path.insert(0,"scripts")
from router_pilot import train
plan=dict(project=1,strong="large",economy="small",threshold=.9,evidence=str(uuid.uuid4()),
          evaluationRun=str(uuid.uuid4()),cutoff=4,expires=5)
def sample(i,split):
    return dict(id=i,at=i,family=str(i),split=split,pair=["large","small"],auto=True,approvedPair=True,
                compatible=True,explicit=False,tool=False,structured=False,highRisk=False,stream=False,
                category="Java",strongNano=2,economyNano=1,turns=1,bytes=80,strongCorrect=True,economyCorrect=True)
rows=[sample(i,name) for i,name in enumerate(("train","calibrate","holdout"))]
data=train(plan,rows)
assert data["status"]=="SHADOW_ONLY" and data["upperNano"]==3 and len(data["curve"])==4
for change in (dict(explicit=True),dict(highRisk=True),dict(approvedPair=False),dict(tool=True),dict(strongNano=None)):
    assert train(plan,[dict(rows[0],**change)])["status"]=="NO_COVERAGE"
for change in (dict(family="0"),dict(at=1),dict(pair=["x","y"])):
    try:train(plan,rows[:2]+[dict(rows[2],**change)])
    except ValueError:pass
    else:raise AssertionError("污染盲集或错配模型")
assert data["artifact"]==train(plan,rows[:2]+[dict(rows[2],economyCorrect=False)])["artifact"]
print("PASS router coverage, family and time splits, holdout isolation")
