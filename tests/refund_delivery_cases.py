"""复用 T01–T10 测试店规则，实际检查每个交付段和最后确认序号。"""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
import sys
sys.path.insert(0,"scripts")
from refund_fixture import SWITCH,SCOPE,rule,digest
from refund_delivery import deliver
from expansion_review import canonical,review


class Delivery(TestCase):
    def setUp(self):
        new,hits=rule("new",14,SWITCH,SWITCH+10000000)
        new.update(amountBasis="NET_REMAINING",currency="TWD")
        proof=dict(group="net",facts=dict(amountBasis="NET_REMAINING",currency="TWD"),span="p3",sourceDigest=digest("net"))
        new["amountProof"]=proof
        new["groups"]["net"]=digest(proof)
        order=dict(SCOPE,paid=SWITCH,requested=SWITCH+13*86400,intent="RETURN_ELIGIBILITY",
                   custom=False,allowed=True,tokenBudget=16,maxCandidates=4,orderRef="demo")
        book=dict(orderRef="demo",currency="TWD",paidMinor=1300,refundedMinor=200,receiptRef="payment")
        refs=[dict(fact=k,group=g,proof=new["groups"][g]) for k,g in
              (("category","limit"),("deadline","limit"),("opened_exception","except"))]
        claims=[dict(kind="ELIGIBILITY",value="ELIGIBLE",citations=refs),
                dict(kind="LAST_DAY",value="2027-01-14",citations=refs),
                dict(kind="REMAINING",value=dict(minor=1100,currency="TWD"),receiptRef="payment",
                     citations=refs+[dict(fact="amountBasis",group="net",proof=digest(proof))])]
        self.data=dict(order=order,book=book,registry=[new],rounds=[[hits[0]],[hits[1]]],claims=claims)
        self.approval=dict(view="v1",epoch=1,deliveryRef="d1",author="a",reviewer="b",
                           orderDigest=digest(order),registryDigest=digest([new]),bookDigest=digest(book))
        self.sent=[]

    def send(self,row):
        self.sent.append(row)
        return digest(row)

    def check(self,**options):
        args=dict(current=lambda:self.approval,send=self.send,remaining_ms=lambda:10)
        return deliver(self.data,self.approval,**dict(args,**options))

    def test_valid(self):
        self.assertEqual(self.check()["lastConfirmed"],3)
        self.assertEqual([r["sequence"] for r in self.sent],[1,2,3])
        self.assertEqual(self.sent[-1]["claim"]["value"]["minor"],1100)

    def test_invalid(self):
        original=deepcopy(self.data)
        for i,change in [(0,dict(text="extra")),(1,dict(value="2027-01-15")),
                         (2,dict(value=dict(minor=1300,currency="TWD"))),(2,dict(citations=[]))]:
            self.data=deepcopy(original)
            self.data["claims"][i].update(change)
            self.assertEqual(self.check()["decision"],"HOLD")
        self.data=original
        self.data["book"]["refundedMinor"]=0
        self.assertEqual(self.check()["decision"],"HOLD")
        self.assertFalse(self.sent)

    def test_missing_basis(self):
        self.data["registry"][0]["amountProof"]["facts"]["currency"]="USD"
        self.approval["registryDigest"]=digest(self.data["registry"])
        self.assertEqual(self.check()["decision"],"HOLD")
        self.assertFalse(self.sent)

    def test_revocation(self):
        for after in range(3):
            self.sent.clear()
            def current():
                return self.approval if len(self.sent)<after else dict(self.approval,epoch=2)
            self.assertEqual(self.check(current=current)["lastConfirmed"],after)
            self.assertEqual(len(self.sent),after)
        def deny(_):
            raise PermissionError()
        self.assertEqual(self.check(send=deny)["status"],"STOPPED")

    def test_unknown(self):
        def send(row):
            result=self.send(row)
            if row["sequence"]==2:
                raise TimeoutError()
            return result
        self.assertEqual(self.check(send=send),dict(lastConfirmed=1,status="UNKNOWN",decision="HOLD"))
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.check(send=lambda _:None)["status"],"UNKNOWN")

    def test_export(self):
        with TemporaryDirectory() as root:
            source,auth=Path(root)/"input",Path(root)/"grant"
            data=dict(schema="expansion-review/1",project=1,kind="refund-delivery",purpose="dev",data=self.data)
            grant=dict(schema="review-grant/1",project=1,kind=data["kind"],purpose="dev",approval=self.approval,
                       enabled=True,expires=100,inputDigest=digest(data))
            source.write_text(canonical(data))
            auth.write_text(canonical(grant))
            result=review(source,auth,digest(grant),1,lambda:10)
            self.assertFalse(result["releaseAllowed"])
            self.assertEqual(result["result"]["mode"],"OFFLINE_REPLAY")
            self.assertEqual(result["result"]["lastConfirmed"],3)
            self.assertNotIn("payment",canonical(result))


if __name__=="__main__":
    main()
