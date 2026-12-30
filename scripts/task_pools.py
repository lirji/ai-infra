"""共享费用按完整账期驱动量分配，最后才截取创建窗口。原币和纳美元均只使用整数。"""
from collections import Counter
import re

from task_steps import ref
from v9_evaluation import array, digest, fields, integer, require

SHARED = {"INFRA","KNOWLEDGE","SYSTEM"}


def convert(amount,numerator,denominator):
    """仅在池级换汇，恰好半个纳美元时向偶数舍入。"""
    value,remainder=divmod(amount*numerator,denominator)
    return value+int(2*remainder>denominator or (2*remainder==denominator and value%2==1))


def distribute(amount,weights):
    """余数相同则按稳定工单键补足；整个池无计量时保留待分配金额。"""
    total=sum(weights.values())
    if not total:
        return {task:0 for task in weights},amount
    shares={}
    remainder={}
    for task,units in weights.items():
        shares[task],remainder[task]=divmod(amount*units,total)
    for task in sorted(weights,key=lambda key:(-remainder[key],key))[:amount-sum(shares.values())]:
        shares[task]+=1
    return shares,0


def allocate_pools(pools,window,tasks,covered,entry_ids):
    """返回本窗已配金额、逐单绑定及未分配标志。缺证不能自行均摊。"""
    amounts=Counter()
    bindings={key:[] for key in tasks}
    pending=False
    seen=set()
    rows=0
    for pool in array(pools,100):
        fields(pool,"poolRef revision previousDigest category periodStart periodEnd evidenceRef currency "
                    "fxRef numerator denominator sourceNano credits excludedNano exclusionRef driverRef drivers")
        name=ref(pool["poolRef"])
        category=ref(pool["category"])
        require(name not in seen and name not in entry_ids and category in SHARED and category in covered)
        seen.add(name)
        revision=integer(pool["revision"],1)
        prior=pool["previousDigest"]
        require(prior is None if revision==1 else type(prior) is str and re.fullmatch("[a-f0-9]{64}",prior))
        for key in ("driverRef","fxRef","evidenceRef"):
            ref(pool[key])
        start=integer(pool["periodStart"])
        end=integer(pool["periodEnd"],start+1,window["cutoff"])
        currency=ref(pool["currency"])
        require(re.fullmatch("[A-Z]{3}",currency))
        num,den=integer(pool["numerator"],1),integer(pool["denominator"],1)
        require(currency!="USD" or num==den==1)
        net=integer(pool["sourceNano"])
        credited=set()
        for credit in array(pool["credits"],1000,0):
            fields(credit,"lineRef nano approvalRef")
            line=ref(credit["lineRef"])
            require(line not in credited and line not in entry_ids and line not in seen)
            credited.add(line)
            seen.add(line)
            ref(credit["approvalRef"])
            net-=integer(credit["nano"],1,net)
        excluded=integer(pool["excludedNano"],0,net)
        if excluded:
            ref(pool["exclusionRef"])
        else:
            require(pool["exclusionRef"] is None)
        source=convert(net,num,den)
        available=convert(net-excluded,num,den)
        require(source<10**38)
        weights={}
        for driver in array(pool["drivers"],10000):
            fields(driver,"taskRef createdAt units")
            task=ref(driver["taskRef"])
            created=integer(driver["createdAt"],0,end-1)
            require(task not in weights)
            # 同一创建窗中的所有参与者必须在本次工单集合里，不能靠改时间跨窗移走费用。
            if task in tasks or window["start"]<=created<window["end"]:
                require(tasks.get(task)==created)
            weights[task]=integer(driver["units"])
        rows+=len(weights)
        require(rows<=50000)
        shares,unallocated=distribute(available,weights)
        require(sum(shares.values())+unallocated==available)
        members=tasks.keys() & weights.keys()
        require(members)
        pending |= unallocated>0
        basis=dict(pool=name,revision=revision,previous=prior,category=category,start=start,end=end,
                   fingerprint=digest(dict(pool,drivers=sorted(pool["drivers"],key=lambda r:r["taskRef"]),
                                           credits=sorted(pool["credits"],key=lambda r:r["lineRef"]))),
                   net=str(source),excluded=str(source-available),unallocated=str(unallocated))
        for task in members:
            amounts[category]+=shares[task]
            bindings[task].append(dict(basis,amount=str(shares[task])))
    return amounts,bindings,pending
