"""原料与加工缺陷的影响范围、并列证据、撤权、裁剪和旋转。"""
import sys
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from expansion_review import graph,analyze,digest
from evidence_search import search,original


def fixture():
    view=dict(tenant="t",partition="p",generation=2,authRevision=1)
    def edge(a,b,ref):
        return dict(tenant="t",partition="p",generation=2,fromRef=a,toRef=b,type="down",
                    validFrom=1,validTo=8,sourceVersion="v",spanRef=ref,reviewState="APPROVED")
    edges=[edge(a,b,str(i)) for i,(a,b) in enumerate((("R","B1"),("R","B2"),("B1","S1"),("B2","S2")))]
    args=dict(view=view,seeds=["R"],types=["down"],at=2,edges=edges)
    grant=dict(view=view,types=["down"],visible=dict(node=list(map(digest,["R","B1","B2","S1","S2"])),
           edge=[digest(digest(e)) for e in edges],source=[digest(("v",str(i))) for i in range(4)]))
    return args,grant


def trace_fixture():
    args,g=fixture()
    a,b,c,d=args["edges"]
    groups={"R":[[a],[b],[a,c],[b,d]],"B1":[[c]]}
    g["cases"]={}
    data=dict(edges=args["edges"],rows={})
    for seed,paths in groups.items():
        gold=list(map(digest,paths))
        g["cases"][seed]=dict(seeds=[seed],types=["down"],at=2,gold=gold)
        direct=dict(nano=1,ms=1,paths=[digest(p) for p in paths if len(p)==1])
        data["rows"][seed]=dict(direct=direct,text=direct,graph=dict(nano=3,ms=3))
    return args,g,data


def page_fixture():
    view=dict(tenant="t",partition="p",generation=1,authRevision=1,renderer="r",space="s",dimension=128)
    target=dict(header="price",row="item",column="amount",footnote="tax",direction="left")
    meta=dict(doc="x",version="v2",page=3,image="i",crop=[0,0,.5,.5],rotation=90)
    cell=dict(cell=target,box=[0,0,.5,.5],valueRef="amount")
    plan=dict(view=view,query="q",visualEnabled=True,target=target,
              visible=dict(a="a",b=digest(dict(view=view,**meta)),c="c"))
    data=dict(view=view,query="q",text=["a","a","b"],visual=["hidden","b","c"],
              pages=dict(b=dict(meta,regions=[cell])))
    trial=dict(cases={},storageBytes=100,indexedPages=30)
    rows={}
    for i in range(30):
        trial["cases"][str(i)]=dict(reviewers=["r1","r2"],cause="TABLE",page="b",
                       box=[0,.25,.25,.5],critical=True,plan=dict(plan,query=str(i)),valueRef="amount")
        hit=dict(nano=3,ms=2,page="b",valueRef="amount")
        rows[str(i)]=dict(search=dict(data,query=str(i),text=["a"]),ocr=dict(nano=1,ms=1,page=None,valueRef=None),
                          visual=hit,region=hit)
    return data,plan,trial,rows,cell


class Evidence(TestCase):
    def test_origin(self):
        args,g,data=trace_fixture()
        r=analyze("trace-trial",data,dict(tracePlan=g),3)
        self.assertEqual((r["gain"],r["decision"]),(1,"REVIEW"))
        g["cases"]["R"]["gold"].pop()
        self.assertEqual(analyze("trace-trial",data,dict(tracePlan=g),3)["arms"]["graph"]["extra"],1)
        g["visible"]["node"].remove(digest("B2"))
        self.assertEqual(len(graph(args,g,3)["paths"]),2)
        self.assertRaises(ValueError,analyze,"trace-trial",data,dict(tracePlan=g),3)

    def test_observed_paths(self):
        _,g,data=trace_fixture()
        g["observedGraph"]=True
        def check():
            return analyze("trace-trial",data,dict(tracePlan=g),3)
        self.assertRaises(ValueError,check)
        for key,row in data["rows"].items():
            row["graph"]["paths"]=list(g["cases"][key]["gold"])
        self.assertEqual(check()["decision"],"REVIEW")
        data["rows"]["R"]["graph"]["paths"].pop()
        self.assertEqual(check()["decision"],"HOLD")
        data["rows"]["R"]["graph"]["paths"].append(digest("unauthorized"))
        self.assertRaises(ValueError,check)

    def test_ties_and_hidden(self):
        args,g=fixture()
        def add(target,ref):
            e=dict(args["edges"][0],spanRef=ref,toRef=target)
            args["edges"].insert(0,e)
            g["visible"]["edge"].append(digest(digest(e)))
            g["visible"]["source"].append(digest(("v",ref)))
        for i in range(11):
            add("secret"+str(i),"x"+str(i))
        out=graph(args,g,3)
        self.assertTrue(out["complete"])
        self.assertEqual(out["examined"],4)
        add("B1","more")
        out=graph(args,g,3)
        self.assertEqual(len(out["paths"]),6)
        args["edges"].reverse()
        self.assertEqual(graph(args,g,3),out)
        g["visible"]["source"].pop()
        self.assertEqual(len(graph(args,g,3)["paths"]),4)

    def test_geometry(self):
        for angle,expected in [(0,[.1,.2,.3,.5]),(90,[.2,.7,.5,.9]),(180,[.7,.5,.9,.8]),(270,[.5,.1,.8,.3])]:
            for a,b in zip(original([.1,.2,.3,.5],[0,0,1,1],angle),expected):
                self.assertAlmostEqual(a,b)

    def test_search(self):
        data,plan,trial,rows,cell=page_fixture()
        r=search(data,lambda:plan)
        self.assertEqual((r["pages"],r["region"]["box"]),(["b","a","c"],[0,.25,.25,.5]))
        self.assertRaises(PermissionError,search,data,iter([plan,plan,plan,dict(plan,visible={})]).__next__)
        def score():
            return analyze("page-trial",dict(planDigest=digest(trial),rows=rows),dict(pageTrial=trial),1)
        self.assertEqual(score()["decision"],"REVIEW")
        trial["cases"]["0"]["reviewers"]=["r1","Ｒ１"]
        self.assertRaises(ValueError,score)
        trial["cases"]["0"]["reviewers"]=["r1","r2"]
        trial["cases"]["0"]["cause"]="TEXT"
        self.assertEqual(score()["decision"],"HOLD")
        data["pages"]["b"]["regions"].append(cell)
        self.assertEqual(search(data,lambda:plan)["decision"],"HOLD")
        data["pages"]["b"]["version"]="v1"
        self.assertRaises(PermissionError,search,data,lambda:plan)
        self.assertRaises(ValueError,search,data,lambda:dict(plan,visualEnabled=False))


if __name__=="__main__":
    main()
