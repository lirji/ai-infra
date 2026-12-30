"""实付账逐版复算。原币按上游行求净额后换汇，迟到分录不能覆盖旧冻结结果。"""
from collections import Counter

from task_pools import convert
from task_steps import ref
from v9_evaluation import array,digest,fields,integer,require


def reconcile(revisions,plan,project,cutoff,expected):
    fields(plan,"project cutoff rates seals")
    require(integer(plan["project"],1)==project and integer(plan["cutoff"])==cutoff)
    seals=array(plan["seals"],1000)
    require(type(plan["rates"]) is dict and plan["rates"])
    history=[]
    lines={}
    amounts=Counter()
    used={}
    credits=set()
    receipts=set()
    previous=None
    last=-1
    for index,batch in enumerate(array(revisions,len(seals),len(seals)),1):
        fields(batch,"revision previous through rows")
        require(integer(batch["revision"])==index and batch["previous"]==previous)
        through=integer(batch["through"],last+1,cutoff)
        seal=seals[index-1]
        fields(seal,"digest author reviewer reason receipt")
        require(ref(seal["author"])!=ref(seal["reviewer"]) and seal["digest"]==digest(batch))
        ref(seal["reason"])
        require(ref(seal["receipt"]) not in receipts)
        receipts.add(seal["receipt"])
        for row in array(batch["rows"],100000):
            fields(row,"provider account line version request currency scale bookedAt price fx mode minor reverses approval")
            key=tuple(ref(row[k]) for k in ("provider","account","line"))
            version=integer(row["version"],1)
            stamp=key,version
            if stamp in used:
                require(digest(row)==used[stamp])
                continue
            used[stamp]=digest(row)
            integer(row["bookedAt"],0,through)
            request=ref(row["request"])
            require(request in expected and row["mode"] in ("DELTA","REPLACE"))
            scale=integer(row["scale"],0,9)
            currency=ref(row["currency"])
            rate=plan["rates"][ref(row["fx"])]
            fields(rate,"currency numerator denominator")
            require(currency==rate["currency"])
            numerator=integer(rate["numerator"],1)
            denominator=integer(rate["denominator"],1)*10**scale
            if currency=="USD":
                require(numerator==rate["denominator"])
            # 同一上游行的归属、价格和换汇依据不可漂移。另开行记录新价格。
            identity=(request,currency,scale,ref(row["price"]),row["fx"],row["mode"])
            current=lines.get(key)
            if current is None:
                require(version==1)
                old=0
            else:
                require(current[0]==identity and version==current[1]+1)
                old=current[2]
            value=integer(row["minor"],-(2**63-1))
            new=value if row["mode"]=="REPLACE" else old+value
            require(new>=0 and (new!=old or version==1))
            if new<old:
                # 冲销绑定同一原账行的前序修订，独立票号只可使用一次。
                require(integer(row["reverses"],1)==version-1)
                approval=ref(row["approval"])
                require(approval not in credits)
                credits.add(approval)
            else:
                require(row["reverses"] is None and row["approval"] is None)
            lines[key]=(identity,version,new)
            amounts[request]+=convert(new*10**9,numerator,denominator)-convert(old*10**9,numerator,denominator)
        previous=seal["digest"]
        last=through
        history.append(dict(revision=index,through=through,digest=previous,knownNano=str(sum(amounts.values())),
                            requests=len(amounts),receipt=seal["receipt"]))
    require(last==cutoff)
    mismatch=sum(expected[k] is None or k not in amounts or expected[k]!=amounts[k] for k in expected)
    return dict(decision="HOLD" if mismatch else "REVIEW",differences=mismatch,revisions=history)
