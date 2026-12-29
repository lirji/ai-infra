"""跨主体、旧代际和无权中间点的负例。"""
from unittest import TestCase,main
import sys
sys.path.insert(0,"scripts")
from knowledge_review import memory,paths,visual_trial


class Knowledge(TestCase):
    def test_lineage(self):
        from evidence_origin import lineage
        scope=dict(tenant="t",app="a",purpose="evaluation")
        grant=dict(scope=scope,generation=1,exposedFamilies=[],revoked=[])
        source=dict(ref="original",family="manual",kind="ORIGINAL",parents=[],
                    rights=["POLICY","TRAIN","DEV","BLIND"],expires=100)
        answer=dict(source,ref="answer",kind="MODEL",parents=["original"],family="answer")
        adoption=dict(answer,ref="adopted",kind="REVIEW",parents=["answer"],family="new")
        summary=dict(adoption,ref="summary",kind="DERIVED",parents=["adopted"])
        data=dict(scope=scope,generation=1,nodes=[summary,adoption,source,answer],
                  uses=[dict(ref="summary",role="POLICY")])
        self.assertEqual(lineage(data,grant,1)["decision"],"HOLD")
        data["uses"]=[dict(ref="summary",role="TRAIN")]
        self.assertEqual(lineage(data,grant,1)["decision"],"HOLD")
        data["uses"]=[dict(ref="summary",role="DEV")]
        self.assertEqual(lineage(data,grant,1)["decision"],"REVIEW")
        data["uses"].append(dict(ref="original",role="BLIND"))
        self.assertEqual(len(lineage(data,grant,1)["findings"]),2)
        data["uses"].pop()
        self.assertEqual(len(lineage(data,dict(grant,revoked=["original"]),1)["isolated"]),4)
        self.assertRaises(ValueError,lineage,data,dict(grant,generation=2),1)
        self.assertRaises(ValueError,lineage,dict(data,nodes=[summary]),grant,1)
        answer["parents"]=["summary"]
        self.assertRaises(ValueError,lineage,data,grant,1)

    def test_memory(self):
        scope=dict(tenant="t",app="a",subject="x",purpose="q",session="s")
        grant=dict(scope=scope,allowed=True,authRevision=1,through=10,latest={"k":2},expires=100,tombstones={"k":1})
        fact=dict(scope=scope,key="k",revision=2,sourceRef="s",ref="r",state="ACTIVE",confirmed=True,expires=90)
        summary=dict(scope=scope,dependencies={"k":2},ref="sum",expires=80,authRevision=1)
        s=dict(scope=scope,authRevision=1,through=10,facts=[dict(fact,revision=1),dict(fact,scope=dict(scope,subject="y")),fact],
               derived=[dict(summary,dependencies={"k":1}),summary])
        self.assertEqual(memory(s,lambda:grant,1),dict(facts=["r"],summaries=["sum"]))
        self.assertEqual(memory(s,lambda:dict(grant,tombstones={"k":2}),1),dict(facts=[],summaries=[]))
        self.assertRaises(PermissionError,memory,s,lambda:dict(grant,through=11),1)
        self.assertRaises(PermissionError,memory,s,iter([grant,None]).__next__,1)

    def test_graph(self):
        view=dict(tenant="t",partition="p",generation=1,authRevision=7)
        def edge(a,b):
            return dict(tenant="t",partition="p",generation=1,fromRef=a,toRef=b,type="uses",validFrom=0,validTo=20,
                        sourceVersion="v1",spanRef="s",reviewState="APPROVED")
        graph={"a":[edge("a","b")],"b":[edge("b","a"),edge("b","c")]}
        def trial(block):
            return paths(view,["a"],["uses"],1,lambda k,n:graph[k],lambda kind,obj:obj!=block,lambda:view)
        self.assertEqual([len(p) for p in trial(None)["paths"]],[1,2])
        self.assertFalse(trial("b")["paths"])
        self.assertFalse(trial(("v1","s"))["paths"])
        graph["a"]*=11
        self.assertTrue(trial(None)["partial"])
        graph["a"][0]["generation"]=2
        self.assertRaises(PermissionError,trial,None)

    def test_pages(self):
        row=dict(pages=["p1"],cited="p1",box=[0,0,1,1],correct=True,nano=2)
        miss=dict(row,pages=["p2"],cited="p2",nano=1)
        cases=[dict(id=str(i),reviewers=["a","b"],page="p1",box=row["box"],critical=True,
                    ocr=miss if i<3 else row,visual=row,region=row) for i in range(30)]
        self.assertEqual(visual_trial(cases)["decision"],"REVIEW")
        cases[-1]["region"]=dict(row,box=[0,0,.1,.1])
        self.assertEqual(visual_trial(cases)["decision"],"HOLD")
        cases[0]["reviewers"]=["a","a"]
        self.assertRaises(ValueError,visual_trial,cases)


if __name__=="__main__":
    main()
