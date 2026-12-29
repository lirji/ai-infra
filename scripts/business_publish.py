"""联动发布工作台应用。沿用 Ai-Infra 已经放行的稳定路由，不自行升灰度或修改预算。"""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import uuid


def require(condition,message):
    if not condition:
        raise ValueError(message)


def fingerprint(row):
    return hashlib.sha256(json.dumps(row,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def evidence(project,read):
    """同一条只读语句重查当前稳定路由和对应的 V54 证据，旧报告不能授权另一次切换。"""
    require(type(project) is int and project>0,"项目编号无效")
    query=f"""select coalesce((select json_build_object(
          'project',p.id,'revision',r.revision,'deployment',d.id,'model',d.model,
          'run',b.run,'artifact',b.summary->>'artifactDigest',
          'knowledge',b.summary->>'knowledgeDigest','contract',b.summary->>'contract')
        from project p join route_revision r on r.project=p.id and r.revision=p.revision
        join deployment d on d.id=r.deployment and d.project=p.id
        join lateral (select * from business_review
            where project=p.id and deployment=d.id and mode='LIVE' order by created desc,run limit 1) b on true
        where p.id={project} and r.baseline is null and d.provider='openai' and d.model like 'gpt-%'
            and (b.baseline+1=r.revision or (b.baseline+2=r.revision and exists (
                select 1 from release_transition c join release_transition f on f.project=c.project
                    and f.previous_revision=c.revision and f.revision=r.revision
                where c.project=p.id and c.revision=b.baseline+1 and c.kind='CANARY' and f.kind='PROMOTE'
                    and c.baseline=b.baseline and f.baseline=b.baseline and c.deployment=d.id and f.deployment=d.id
                    and c.review_run=b.run and f.review_run=b.run and c.evidence_digest=f.evidence_digest
                    and f.evidence_digest=encode(sha256(convert_to(b.summary::text,'UTF8')),'hex'))))
            and b.created<=r.created and business_ready(p.id,b.baseline,d.id)
        )::text,'null')"""
    approved=json.loads(read(query))
    require(approved,"无匹配的稳定 GPT 路由与有效双跑证据")
    return approved


def check_target(call,alias,approved):
    """别名只是路由入口。要求工作台运行实例按当前租户解析出的项目与固定型号同时匹配。"""
    require(isinstance(alias,str) and re.fullmatch("[a-z][a-z0-9-]{0,63}",alias),"无效模型别名")
    target=call("release-target?alias="+alias)
    require(target==dict(project=approved["project"],model=approved["model"])
            and type(target["project"]) is int,"工作台项目或型号与批准版本不匹配")


def plan(call,gate,project,app,state):
    """只保存标识、摘要与版本号，禁止把草稿、密钥或提示词落盘。"""
    require(state in ("TEAM","PERSONAL"),"发布范围无效")
    app=str(uuid.UUID(app))
    approved=gate(project)
    draft=call(app+"/history")[0]
    require(draft["mine"] and draft["kind"]=="app" and draft["state"]=="DRAFT"
            and draft["id"]==app,"只接受自己的应用草稿")
    pins={}
    def dependency(asset,kind):
        key=str(uuid.UUID(asset))
        row=call(key)
        require(row["id"]==key and row["kind"]==kind and row["state"] in ("TEAM","PERSONAL")
                and (state!="TEAM" or row["state"]=="TEAM"),"依赖已撤回或可见范围不符")
        pins[key]=row["revision"]
        return row["config"]
    agent=dependency(draft["config"]["model"],"agent")
    route=dependency(agent["model"],"route")
    if agent.get("library"):
        dependency(agent["library"],"library")
    require(not route.get("fallback") and route["provider"]=="openai","未核准的供应商或回退")
    check_target(call,route["model"],approved)
    return dict(app=app,expected=draft["revision"],state=state,pins=pins,alias=route["model"],
                draft=fingerprint(draft),evidence=approved)


def apply(call,gate,frozen):
    """写前重查，响应丢失后仅查历史。存在并发修改时交由人工复核。"""
    project=frozen["evidence"]["project"]
    app=str(uuid.UUID(frozen["app"]))
    history=call(app+"/history")
    row=history[0]
    if row["revision"]==frozen["expected"]:
        require(plan(call,gate,project,app,frozen["state"])==frozen,"发布计划已失效")
        require(gate(project)==frozen["evidence"],"写入前路由已变更")
        try:
            call(app+"/release",{k:frozen[k] for k in ("expected","state","pins")})
        except (OSError,http.client.HTTPException):
            pass
        history=call(app+"/history")
        row=history[0]
    require(len(history)>=2 and fingerprint(history[1])==frozen["draft"]
            and row["mine"] and row["id"]==app and row["kind"]=="app"
            and row["revision"]==frozen["expected"]+1 and row["state"]==frozen["state"]
            and row["config"]["pins"]==frozen["pins"] and row["title"]==history[1]["title"]
            and row["config"]["model"]==history[1]["config"]["model"],
            "结果未确认，请检查历史，勿重放写入")
    require(gate(project)==frozen["evidence"],"应用已发布但路由已变化，需复核并按历史恢复")
    check_target(call,frozen["alias"],frozen["evidence"])
    return dict(application=app,revision=row["revision"],run=frozen["evidence"]["run"])


def workspace(path,body=None):
    """仅直连本机工作台。禁止代理、重定向和从计划文件选择凭据目的地。"""
    client=http.client.HTTPConnection("127.0.0.1",int(os.environ["WORKSPACE_PORT"]),timeout=8)
    try:
        client.request("GET" if body is None else "PUT","/chat/workspace/assets/"+path,
                       None if body is None else json.dumps(body),
                       {"Content-Type":"application/json","X-Internal-Token":os.environ["WORKSPACE_TOKEN"]})
        response=client.getresponse()
        require(response.status==200,f"工作台响应 {response.status}")
        return json.loads(response.read(4_194_304))
    finally:
        client.close()


if __name__=="__main__":
    from business_history import record
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    preview=commands.add_parser("plan")
    preview.add_argument("project",type=int)
    preview.add_argument("application",type=uuid.UUID)
    preview.add_argument("state",choices=["TEAM","PERSONAL"])
    preview.add_argument("file",type=Path)
    commands.add_parser("apply").add_argument("file",type=Path)
    args=parser.parse_args()
    def current(project):
        return evidence(project,record)
    if args.command=="plan":
        result=plan(workspace,current,args.project,str(args.application),args.state)
        with args.file.open("x") as out:
            json.dump(result,out,sort_keys=True)
    else:
        result=apply(workspace,current,json.loads(args.file.read_text()))
    print(json.dumps(result))
