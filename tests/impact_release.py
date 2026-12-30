"""真实管理接口走原发布事务。只在临时库登记模拟项目和独立评测材料。"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from uuid import uuid4
import check


def verify(sql):
    def member(login,revision,person,active=True):
        sql(f"""select sync_task_membership(2,'beta','{login}',{revision},'{person}','{login}','support',
            {active},now()+interval '1 hour',gen_random_uuid())""")
    def grant(actor,revision,action="REVIEW",app="support"):
        sql(f"""insert into feature_grant(project,tenant_ref,subject_ref,app,action,valid_until,revision,org_revision)
            values(2,'beta','{actor}','{app}','{action}',now()+interval '1 hour',1,{revision})
            on conflict(project,tenant_ref,subject_ref,app,action) do update set org_revision=excluded.org_revision""")
    member("executor",1,"runner")
    grant("executor",1,"EVAL_RUN")
    member("admin",1,"alice")
    member("team",1,"alice")
    grant("team",1)
    sql("insert into impact_scope(project,tenant_ref,generation,scope_digest) values(2,'beta',1,repeat('a',64))")
    body="候选甲"
    version=lambda:int(sql("select coalesce(max(version),0) from prompt_revision where project=2"))
    def prompt(trial=None,text=body,status=412,expected=None,percent=100):
        return check.manage("/platform/prompt",dict(version=version() if expected is None else expected,
            body=text,percent=percent,impactId=trial),status=status,user="admin")
    def register(target=body,kind="PROMPT",author="author",valid=True,executor="executor"):
        trial=str(uuid4())
        pin=sha256(target.encode()).hexdigest()
        cases={str(i):dict(base=str(i)*64,candidate=str(i+2)*64,writes=0,verdict=v)
               for i,v in enumerate(("EXPECTED_CHANGE","UNCHANGED"),1)}
        if not valid:
            del cases["1"]["candidate"]
        sql(f"""insert into impact_trial select '{trial}',s.project,s.generation,s.scope_digest,'{kind}',
            '{author}',p.revision,{version()},r.version,'{pin}',100,repeat('e',64),2,'{json.dumps(cases)}',true,
            extract(epoch from now()+interval '1 hour')::bigint,
            array(select impact_stamp from feature_grant where project=2 and action='EVAL_RUN' and subject_ref='{executor}')
            from impact_scope s join project p on p.id=s.project join routing_policy r on r.project=p.id where p.id=2""")
        return trial
    def path(trial):
        return "/impacts/"+trial
    def fingerprint(trial):
        response=check.manage(path(trial),user="admin")
        assert response["cases"]==2 and "author" not in response
        return response["fingerprint"]
    def vote(trial,user="admin",approved=True,status=200,pin=None):
        check.manage(path(trial)+"/review",dict(fingerprint=pin or fingerprint(trial),approved=approved),
                     user=user,status=status)
    def approve(trial):
        vote(trial)
        vote(trial,"team")
        return trial
    prompt()
    check.manage(path(register(valid=False)),status=404)
    pending=register()
    check.manage(path(pending),status=404,user="admin")
    grant("admin",1)
    fingerprint(pending)
    member("alias",1,"alice")
    grant("alias",1,"EVAL_RUN")
    alias=register(executor="alias")
    check.manage(path(alias),user="admin",status=404)
    own=register(author="alice")
    check.manage(path(own),status=404)
    vote(own,status=409,pin=sql(f"select fingerprint from current_impact where trial='{own}'"))
    first=register()
    check.manage(path(first),user="admin",p=1,status=404)
    vote(first,pin="0"*64,status=409)
    vote(first)
    vote(first)
    vote(first,approved=False,status=409)
    vote(first,"team",status=409)
    prompt(first)
    member("team",2,"bob")
    grant("team",2)
    vote(first,"team")
    prompt(first,text="候选乙")
    prompt(first,percent=50)
    prompt(first,expected=version()+1,status=409)
    assert sql("select count(*) from impact_consumption")=="0"
    member("team",3,"bob",False)
    prompt(first)
    member("team",4,"bob")
    grant("team",4)
    prompt(first)
    # 缺少第 5 版身份时，即使收到第 6 版的在职状态，审批也不可用。
    gap=register()
    vote(gap)
    for revision,active,frontier in ((6,True,4),(5,False,6)):
        assert sql(f"""select receive_task_membership(2,'beta','team',{revision},'bob','team','ops',
                     {active},now()+interval '1 hour',gen_random_uuid())""")==str(frontier)
        if revision==6:
            vote(gap,"team",status=409)
    grant("team",6)
    vote(gap,"team")
    sql("delete from feature_grant where project=2 and subject_ref='team' and action='REVIEW'")
    grant("team",6)
    prompt(gap)
    vote(gap,"team",status=409)
    revoked=approve(register())
    sql("delete from feature_grant where project=2 and action='EVAL_RUN'")
    grant("executor",1,"EVAL_RUN")
    check.manage(path(revoked),status=404)
    prompt(revoked)
    grant("executor",1,"EVAL_RUN","second")
    multi=register()
    check.manage(path(multi),status=404)
    grant("admin",1,app="second")
    grant("team",6,app="second")
    fingerprint(multi)
    denied=register()
    vote(denied)
    vote(denied,"team",False)
    prompt(denied)
    stale=approve(register())
    sql("update impact_scope set generation=generation+1")
    prompt(stale)
    expired=approve(register())
    sql(f"update impact_trial set expires=0 where trial='{expired}'")
    prompt(expired)
    approved=approve(register())
    old=version()
    def race(_):
        import urllib.request
        import base64
        import os
        auth=base64.b64encode(("admin:"+os.environ["ADMIN_PASSWORD"]).encode()).decode()
        request=urllib.request.Request(check.admin+"2/platform/prompt",json.dumps(dict(version=old,body=body,
            percent=100,impactId=approved)).encode(),{"X-Nexus":"console","Authorization":"Basic "+auth,
            "Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(request,timeout=10) as response:
                return response.status
        except urllib.error.HTTPError as e:
            return e.code
    with ThreadPoolExecutor(2) as workers:
        assert sorted(workers.map(race,range(2)))==[200,412]
    assert version()==old+1
    assert sql("select count(*) from impact_consumption")=="1"
    target=sql("select id from deployment where project=2 and provider='mock' limit 1")
    expected=int(sql("select revision from project where id=2"))
    req=check.publish(target,expected)
    check.manage("/revisions",req,status=412)
    req["impactId"]=approve(register(target,"MODEL"))
    assert check.manage("/revisions",req)==check.manage("/revisions",req)
    check.manage("/revisions",dict(req,impactId=first),status=409)
    assert sql("select count(*) from impact_consumption")=="2"
    prompt(approve(register("恢复稳定正文")),text="恢复稳定正文",status=200)
    assert version()==old+2
    print("PASS independent impact votes, stale and expired evidence, revocation, race, CAS rollback and model replay")
