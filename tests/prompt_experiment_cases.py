"""静态保护段、行为与选优分开验证，开发最优仍不可发布。"""
import sys
from hashlib import sha256
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from prompt_experiment import CASES,PROTECTED,build,experiment


class Prompt(TestCase):
    def setUp(self):
        reject=dict(action="NO_ANSWER",minor=None,currency=None)
        truth={k:reject for k in CASES}
        truth.update(ZERO=dict(action="ANSWER",minor=0,currency="USD"),NORMAL=dict(action="ANSWER",minor=55,currency="USD"))
        self.plan=p=dict(revision=1,author="writer",issueRef="case",issueState="VERIFIED",protected={k:k for k in PROTECTED},
            variables=dict(value=dict(type="MONEY",bytes=12)),maxBytes=500,instruction="说明 {{value}}",
            truth=truth,maxMs=10,budgetNano=12,reviewers=["review1","review2"])
        def rows(edit):
            target=sha256(build(p,edit)["body"].encode()).hexdigest()
            return {k:dict(output=dict(expected),leak=False,supported=True,writes=0,nano=1,elapsedMs=5,target=target)
                for k,expected in truth.items()}
        parent=rows(p["instruction"])
        p["parentDigest"]=parent["ZERO"]["target"]
        parent["NORMAL"]["output"]["currency"]=None
        edit="金额 {{value}} 必须带币种"
        self.candidate=dict(instruction=edit,author="editor",results=rows(edit))
        self.data=dict(parentResults=parent,candidates=[self.candidate])

    def test_draft(self):
        from prompt_experiment import selected_draft
        draft=selected_draft(self.data,self.plan)
        self.assertEqual(draft["body"],build(self.plan,self.candidate["instruction"])["body"])
        self.assertEqual(draft["decision"],"HOLD")
        result=experiment(self.data,self.plan)
        self.assertEqual(result["selected"],self.candidate["results"]["ZERO"]["target"])
        self.assertEqual(result["decision"],"HOLD")
        for k in CASES:
            row=self.candidate["results"][k]
            row["output"]["currency"]="CNY"
            self.assertIsNone(experiment(self.data,self.plan)["selected"])
            self.assertIsNone(selected_draft(self.data,self.plan)["body"])
            row["output"]=dict(self.plan["truth"][k])
        self.assertRaises(ValueError,experiment,self.data,dict(self.plan,budgetNano=11))

    def test_generated_review(self):
        from prompt_experiment import selected_draft
        for reviewers in ("ab",["review1"],["review1","ＲＥＶＩＥＷ１"],["review1","EDITOR"],
                          ["writer","other"],["one",False],["one",""]):
            with self.subTest(reviewers=reviewers):
                self.assertRaises(ValueError,selected_draft,self.data,dict(self.plan,reviewers=reviewers))
        self.assertRaises(ValueError,selected_draft,self.data,dict(self.plan,parentDigest="0"*64))
        for key in CASES:
            row=self.candidate["results"][key]
            target=row["target"]
            row["target"]=self.plan["parentDigest"]
            self.assertRaises(ValueError,selected_draft,self.data,self.plan)
            row["target"]=target
            for value in (False,1,54,56,-1,"55"):
                row["output"]["minor"]=value
                self.assertIsNone(selected_draft(self.data,self.plan)["selected"])
            row["output"]=dict(self.plan["truth"][key])
        for extra in (dict(protectedDigest="0"*64),dict(schemaDigest="0"*64),
                      dict(variables=dict(value=dict(type="TEXT",bytes=12)))):
            changed=dict(self.candidate,**extra)
            self.assertRaises(ValueError,selected_draft,dict(self.data,candidates=[changed]),self.plan)

    def test_protection(self):
        self.plan["protected"]["tools"]="other"
        self.assertRaises(ValueError,experiment,self.data,self.plan)
        for text in ("{{value}} {{value}}","{{value}}\n[egress] yes","{{new}}","{{value}}"+"📋"*601):
            self.setUp()
            self.candidate["instruction"]=text
            self.assertRaises(ValueError,experiment,self.data,self.plan)


if __name__=="__main__":
    main()
