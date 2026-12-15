"""本地运营接口、租户隔离、费用覆盖率与评测完整性。"""
from check import manage, call
from decimal import Decimal
import uuid


def run():
    def admin(path,body=None,status=200):
        return manage(path,body,status,p=1,user="admin")
    manage("/insights",p=1,status=403)
    manage("/evaluate",{},403)
    manage("/alerts",status=403)
    manage("/vectors",p=1,status=403)
    state=admin("/vectors")
    assert state["model"]=="text-embedding-3-small" and state["nano"]==state["tokens"]*20
    call("http://127.0.0.1:19101/internal/v1/paper",headers={"X-Service":"invalid"},status=403)
    admin("/insights?days=2",status=400)
    call("http://127.0.0.1:19101/internal/v1/comparison",
         dict(mini=str(uuid.uuid4()),full=str(uuid.uuid4()),miniPass=True,fullPass=True),
         {"X-Service":"invalid"},403)
    team=manage("/insights")
    assert not team["admin"] and not team["costs"]
    report=admin("/insights?days=30")
    assert report["days"]==30 and report["admin"]
    today=sum(Decimal(str(r["usd"] or 0)) for r in report["costs"] if r["day"]==report["today"])
    assert today==Decimal(str(report["budget"]["settled_usd"]))
    item=admin("/evaluate",{})["id"]
    local=[s for s in admin("/insights")["samples"] if s["run_id"]==item]
    assert len(local)==6 and all(s["request_id"] is None for s in local)
    assert not any(s["run_id"]==item for s in manage("/insights")["samples"])
    assert {s["variant"]:sum(row["passed"] for row in local if row["variant"]==s["variant"])
            for s in local}=={"mock-chat / 2":1,"mock-chat / 8":3}
    print("Insights: permissions, daily reconciliation, six local scores and isolation OK")


if __name__=="__main__":
    run()
