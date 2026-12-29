"""只核对冻结清单，合成位点不能用于实际切换。"""
import sys
sys.path.insert(0,"scripts")
from v9_evaluation import recovery,digest

plan=dict(schema="v9-recovery/1",source="primary",destination="standby",hardware="cpu",
          build="v9",owner="operator",frozenAt=1,maxRtoMs=100,maxRpoMs=5,maxMissing=1,deleted=["retired"])
store=dict(through=9,digest="a"*64,expectedDigest="a"*64,absent=["retired"])
row=dict(source="primary",destination="standby",hardware="cpu",build="v9",offline=True,failureAt=100,backupAt=50,
         confirmedAt=95,recoveredAt=90,confirmedSeq=10,recoveredSeq=9,firstValidAt=200,fullCapacityAt=300,
         authMatches=True,contentMatches=True,billingMatches=True,
         stores={k:store for k in "originals jobs registry catalog vectors search graph iam approvals keyRefs ledger receipts deletions".split()})
def test(**changes):
    return recovery(plan,dict(manifest=digest(plan),rows=[dict(row,**changes)]))
assert test()==dict(passed=True,integrity=True,rtoMs=100,rpoMs=5,fullCapacityMs=200,missing=1,productionDecision="HOLD")
for change in (dict(firstValidAt=201),dict(recoveredSeq=8),dict(offline=False),dict(authMatches=False),dict(billingMatches=False),
               dict(stores=dict(row["stores"],vectors=dict(store,absent=[]))),dict(stores=dict(row["stores"],iam=dict(store,through=8)))):
    assert not test(**change)["passed"]
for change in (dict(hardware="gpu"),dict(stores={}),dict(backupAt=99)):
    try:test(**change)
    except ValueError:pass
    else:raise AssertionError("不同硬件、缺存储或水位倒退被误认")
print("PASS cold recovery coverage, deletion, hardware and watermarks")
