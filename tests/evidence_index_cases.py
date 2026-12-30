"""独立空间、可见原件清单及按源撤销。"""
import sys
from copy import deepcopy
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from evidence_index import pages,relations,digest
from evidence_search_cases import fixture


def visual():
    view=dict(tenant="a",partition="p",generation=3,authRevision=4,renderer="r1",space="v1",dimension=2)
    target=dict(header="price",row="item",column="amount",footnote="tax",direction="left")
    config=dict(view=view,query="Q",visualEnabled=True,visible={},target=target)
    plan=dict(search=config,model="m",entries={},queryDigest=digest([view,"m","Q",[1,0]]))
    data=dict(query="Q",vector=[1,0],index=[],text=["hidden","1"],pages={})
    for i,v in enumerate(([1,0],[10,1],[1,3],[0,1],[-1,3],[-1,0])):
        ref=str(i)
        meta=dict(doc="document",version="v2",page=i+1,image=digest(i),crop=[0,0,1,1],rotation=90)
        regions=[dict(cell=target if not i else dict(target,header="subtotal"),box=[0,0,.5,.5],valueRef="v")]
        item=dict(ref=ref,vector=v,meta=meta,regionsDigest=digest(regions))
        data["index"].append(item)
        config["visible"][ref]=digest(dict(view=view,**meta))
        plan["entries"][ref]=digest([view,"m",item])
        if i<2:
            data["pages"][ref]=dict(meta,regions=regions)
    data["index"].append(dict(ref="hidden"))
    return data,plan


def register(data,g):
    g["sources"]={}
    for e in data["edges"]:
        ref=digest((e["sourceVersion"],e["spanRef"]))
        if ref in g["visible"]["source"] and digest(e["toRef"]) in g["visible"]["node"] and digest(e["fromRef"]) in g["visible"]["node"]:
            g["sources"][ref]=digest([digest(e)])


class Index(TestCase):
    def test_pages(self):
        data,p=visual()
        data["index"].reverse()
        r=pages(data,lambda:p)
        self.assertEqual(r["visual"],list("01234"))
        self.assertEqual(r["region"],dict(page="0",box=[0,.5,.5,1],valueRef="v"))
        self.assertFalse(r["answerAllowed"])
        self.assertRaises(PermissionError,pages,data,iter([p,p,dict(p,entries={})]).__next__)
        self.assertRaises(ValueError,pages,data,lambda:dict(p,model="changed"))
        for field in ("page","image","rotation"):
            other=deepcopy(data)
            other["index"][-1]["meta"][field]=2
            self.assertRaises(ValueError,pages,other,lambda:p)
        data["pages"]["0"]["regions"][0]["valueRef"]="forged"
        self.assertRaises(ValueError,pages,data,lambda:p)

    def test_graph(self):
        data,g=fixture()
        register(data,g)
        self.assertEqual(len(relations(data,lambda:g,3)["paths"]),4)
        self.assertRaises(ValueError,relations,dict(data,edges=data["edges"][1:]),lambda:g,3)
        self.assertRaises(PermissionError,relations,data,iter([g,g,dict(g,sources={})]).__next__,3)
        g["visible"]["node"].remove(digest("B2"))
        register(data,g)
        self.assertEqual(len(relations(data,lambda:g,3)["paths"]),2)
        g["visible"]["source"].remove(digest(("v","0")))
        register(data,g)
        self.assertEqual(relations(data,lambda:g,3)["paths"],[])
        self.assertRaises(ValueError,relations,dict(data,types=["up"]),lambda:g,3)

    def test_limits(self):
        data,g=fixture()
        for i in range(11):
            e=dict(data["edges"][0],spanRef=f"x{i}",toRef=f"T{i}")
            data["edges"].append(e)
            g["visible"]["node"].append(digest(e["toRef"]))
            g["visible"]["source"].append(digest(("v",e["spanRef"])))
            g["visible"]["edge"].append(digest(digest(e)))
        register(data,g)
        r=relations(data,lambda:g,3)
        self.assertFalse(r["complete"])
        self.assertEqual(r["decision"],"HOLD")
        data["edges"].reverse()
        self.assertEqual(r,relations(data,lambda:g,3))


if __name__=="__main__":
    main()
