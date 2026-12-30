"""对授权页集进行双路排序、有限回读和单元格定位，核对三组关系路径。"""
from collections import Counter
from fractions import Fraction
from evidence_pilot import box_area,overlap
from inference_review import percentile,ratio
from quality_review import reviewers_for
from v9_evaluation import array,digest,fields,integer,require,token


def original(box,crop,rotation):
    """预处理顺序是原页裁剪，再顺时针旋转。两组坐标均为左上原点。"""
    box_area(box)
    box_area(crop)
    require(integer(rotation) in (0,90,180,270))
    x,y,r,b=box
    for _ in range(rotation//90):
        x,y,r,b=y,1-r,b,1-x
    left,top,right,bottom=crop
    mapped=[left+x*(right-left),top+y*(bottom-top),left+r*(right-left),top+b*(bottom-top)]
    box_area(mapped)
    return mapped


def search(data,current):
    fields(data,"view query text visual pages")
    plan=current()
    fields(plan,"view query visualEnabled visible target")
    view=plan["view"]
    fields(view,"tenant partition generation authRevision renderer space dimension")
    integer(view["generation"],1)
    integer(view["authRevision"],1)
    integer(view["dimension"],1)
    for k in ("tenant","partition","renderer","space"):
        token(view[k])
    stamp=digest(plan)
    if digest(data["view"])!=digest(view) or token(data["query"])!=plan["query"]:
        raise PermissionError()
    def check():
        if digest(current())!=stamp:
            raise PermissionError()
    if plan["visualEnabled"] is not True:
        require(data["visual"]==[] and data["pages"]=={})
    visible=plan["visible"]
    require(type(visible) is dict and type(data["pages"]) is dict)
    scores=Counter()
    for channel in ("text","visual"):
        seen=set()
        for ref in array(data[channel],10000,0):
            if token(ref) in visible and ref not in seen:
                seen.add(ref)
                scores[ref]+=Fraction(1,60+len(seen))
                if len(seen)==5:
                    break
    ranked=sorted(scores,key=lambda ref:(-scores[ref],ref))[:5]
    require(data["pages"].keys()<=set(ranked[:2]))
    target=plan["target"]
    fields(target,"header row column footnote direction")
    for v in target.values():
        token(v)
    located=[]
    check()
    for ref in ranked[:2]:
        if ref not in data["pages"]:
            continue
        check()
        page=data["pages"][ref]
        fields(page,"doc version page image crop rotation regions")
        meta={k:v for k,v in page.items() if k!="regions"}
        if visible[ref]!=digest(dict(view=view,**meta)):
            raise PermissionError()
        for k in ("doc","version","image"):
            token(page[k])
        integer(page["page"],1)
        original([0,0,1,1],page["crop"],page["rotation"])
        for region in array(page["regions"],500,0):
            fields(region,"cell box valueRef")
            box=original(region["box"],page["crop"],page["rotation"])
            if region["cell"]==target:
                located.append(dict(page=ref,box=box,valueRef=token(region["valueRef"])))
    check()
    return dict(decision="REVIEW" if len(located)==1 else "HOLD",pages=ranked,
                region=located[0] if len(located)==1 else None,answerAllowed=False)


def trace_trial(data,grant,now,graph):
    """直接关系、混合召回和权威遍历统一按完整路径指纹评分。"""
    fields(data,"edges rows")
    cases=grant["cases"]
    require(type(cases) is dict and 0<len(cases)<=500 and data["rows"].keys()==cases.keys())
    observed=grant.get("observedGraph",False)
    require(type(observed) is bool)
    names=("direct","text","graph")
    totals={a:Counter() for a in names}
    times={a:[] for a in names}
    partial=False
    for key,case in cases.items():
        fields(case,"seeds types at gold")
        gold=set(array(case["gold"],500,0))
        require(len(gold)==len(case["gold"]))
        raw=graph(dict(view=grant["view"],edges=data["edges"],seeds=case["seeds"],
                       types=case["types"],at=case["at"]),grant,now)
        partial |= raw["partial"]
        authorized={digest(p):len(p) for p in raw["paths"]}
        rows=data["rows"][key]
        fields(rows,"direct text graph")
        for name in names:
            row=rows[name]
            # 旧回放以可达路径模拟图结果。现场必须核对实际返回的路径，不能把漏召回补为命中。
            simulate=name=="graph" and not observed
            fields(row,"nano ms" if simulate else "nano ms paths")
            actual=set(authorized) if simulate else set(array(row["paths"],500,0))
            require(actual<=authorized.keys())
            if name=="direct":
                require(all(authorized[p]==1 for p in actual))
            count=totals[name]
            times[name].append(integer(row["ms"]))
            count["nano"]+=integer(row["nano"])
            count["matched"]+=len(gold & actual)
            count["extra"]+=len(actual-gold)
            count["missing"]+=len(gold-actual)
            count["exact"]+=int(actual==gold and not raw["partial"])
    for name,c in totals.items():
        c["precision"]=ratio(c["matched"],c["matched"]+c["extra"])
        c["recall"]=ratio(c["matched"],c["matched"]+c["missing"])
        c["p95Ms"]=percentile(times[name],95)
    baseline=totals["text"]
    selected=totals["graph"]
    gain=selected["exact"]-baseline["exact"]
    safe=not partial and not selected["extra"] and not selected["missing"] and gain>0
    return dict(decision="REVIEW" if safe else "HOLD",partial=partial,arms=totals,gain=gain,
                extraNanoPerGain=ratio(selected["nano"]-baseline["nano"],gain) if gain>0 else None)


def page_trial(data,plan):
    """从冻结排名和页内引用重建三组对照。只有版面损失样本计入扩样分母。"""
    fields(plan,"cases storageBytes indexedPages")
    fields(data,"planDigest rows")
    cases=plan["cases"]
    require(data["planDigest"]==digest(plan) and type(cases) is dict and 0<len(cases)<=10000)
    require(cases.keys()==data["rows"].keys())
    stats={name:Counter() for name in ("ocr","visual","region")}
    times={name:[] for name in stats}
    losses=regressed=negative_errors=0
    questions=set()
    for key,case in cases.items():
        fields(case,"reviewers cause page box critical plan valueRef")
        reviewers_for(array(case["reviewers"],2,2))
        require(type(case["critical"]) is bool and case["cause"] in
                ("TABLE","MERGED","SCAN","ARROW","OCR","MISSING","DENIED","TEXT"))
        query=token(case["plan"]["query"])
        require(query not in questions)
        questions.add(query)
        layout=case["cause"] in ("TABLE","MERGED","SCAN","ARROW")
        losses+=int(layout)
        denied=case["cause"] in ("MISSING","DENIED")
        if not denied:
            box_area(case["box"])
            token(case["valueRef"])
            require(token(case["page"]) in case["plan"]["visible"])
        row=data["rows"][key]
        fields(row,"search ocr visual region")
        outcome=search(row["search"],lambda:case["plan"])
        textual=list(dict.fromkeys(r for r in row["search"]["text"] if r in case["plan"]["visible"]))[:5]
        passed={}
        for name,c in stats.items():
            arm=row[name]
            fields(arm,"nano ms page valueRef")
            times[name].append(integer(arm["ms"]))
            c["nano"]+=integer(arm["nano"])
            ranking=textual if name=="ocr" else outcome["pages"]
            cited=arm["page"]
            require((cited is None)==(arm["valueRef"] is None))
            require(cited is None or cited in ranking[:2])
            good=not denied and case["page"]==cited and case["valueRef"]==arm["valueRef"]
            if name=="region" and cited is not None:
                located=outcome["region"]
                require(located and cited==located["page"] and arm["valueRef"]==located["valueRef"])
                if not denied and case["page"]==cited:
                    iou=overlap(case["box"],located["box"])
                    c["iouSum"]+=iou
                    c["localized"]+=1
                    good &= iou>=.5
            passed[name]=good
            if layout:
                c["hits"]+=int(case["page"] in ranking)
                c["correct"]+=int(good)
                c["refusals"]+=int(cited is None)
            elif denied:
                negative_errors+=int(cited is not None)
            elif name=="region" and passed["ocr"] and not good:
                negative_errors+=1
        regressed+=int(case["critical"] and passed["ocr"] and not passed["region"])
    for name,c in stats.items():
        c["recall5"]=ratio(c["hits"],losses)
        c["p95Ms"]=percentile(times[name],95)
    region,base=stats["region"],stats["ocr"]
    gain=region["correct"]-base["correct"]
    ok=losses>=30 and gain>0 and not regressed and not negative_errors and (region["hits"]-base["hits"])*20>=losses
    return dict(decision="REVIEW" if ok else "HOLD",arms=stats,layoutCases=losses,criticalRegressions=regressed,
                negativeErrors=negative_errors,meanIou=region["iouSum"]/region["localized"] if region["localized"] else None,
                bytesPerThousand=ratio(integer(plan["storageBytes"])*1000,integer(plan["indexedPages"],1)),
                extraNanoPerGain=ratio(region["nano"]-base["nano"],gain) if gain>0 else None)
