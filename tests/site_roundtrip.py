"""受控往返须零遗漏，沿用原恢复门槛且第二程重新隔离。"""
from roundtrip_fixture import fixture
from expansion_review import analyze,digest

plan,legs,faults=fixture()
q=legs[1]["proof"]
def check():
    return analyze("site-roundtrip",dict(planDigest=digest(plan),legs=legs,faults=faults),dict(roundtripPlan=plan),1)

assert check()["decision"]=="REVIEW"
for row,key,value in [(legs[0],"pending",1),(legs[1],"epoch",2),(legs[1]["fences"]["domain"],"writes",1),
                      (faults[2],"repeatedCharges",1),(faults[0],"sourceReads",1),(legs[1],"approval","approval0"),
                      (q["network"]["ledger"],"successful",1),(q["load"][0],"errors",1)]:
    before=row[key]
    row[key]=value
    try:
        check()
    except ValueError:
        pass
    else:
        raise AssertionError(key)
    row[key]=before
plan["maxWriteMs"]=119
assert check()["decision"]=="HOLD"
print("PASS 13 stores, reverse synchronization, fencing, interruption, recovery and first write")
