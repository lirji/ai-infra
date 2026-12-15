"""离线检查拟接入的 OIDC 元数据和项目映射。不联网，不接收令牌或登录凭证。"""
import argparse,json
from pathlib import Path
from urllib.parse import urlsplit

def require(ok,message):
    if not ok:raise ValueError(message)

def text(value):
    return isinstance(value,str) and 0<len(value)<=512 and not any(c.isspace() for c in value)

def endpoint(url):
    require(text(url),"地址为空或含空白")
    u=urlsplit(url)
    require(u.scheme=="https" and u.hostname and not (u.username or u.password or u.query or u.fragment),"需使用不含凭证和参数的 HTTPS 地址")
    return u.hostname,u.port or 443

def validate(plan,metadata):
    require(isinstance(plan,dict) and set(plan)=={"issuer","client_id","audience","redirect_uri","groups_claim","bindings"},"接入配置字段不完整或含多余字段")
    origin=endpoint(plan["issuer"])
    require(isinstance(metadata,dict) and metadata.get("issuer")==plan["issuer"],"签发方不匹配")
    require(all(text(plan[k]) for k in ("client_id","audience","groups_claim")),"缺少客户端、受众或组声明")
    require(plan["client_id"]!=plan["audience"],"客户端与资源受众必须不同")
    require(plan["redirect_uri"]=="http://127.0.0.1:19104/","仅准备本机回调")
    for k in ("authorization_endpoint","token_endpoint","jwks_uri"):
        require(endpoint(metadata.get(k))==origin,"当前接入计划仅接受同源端点")
    for k,v in (("response_types_supported","code"),("code_challenge_methods_supported","S256"),("scopes_supported","openid")):
        require(isinstance(metadata.get(k),list) and v in metadata[k],"缺少接入能力 "+v)
    require(isinstance(plan["bindings"],list) and plan["bindings"],"未定义组映射")
    groups={}
    for row in plan["bindings"]:
        require(isinstance(row,dict) and set(row)=={"group","role","project"},"组映射格式不正确")
        group=row["group"]
        require(text(group) and group not in groups and "*" not in group,"组名重复、无效或含通配符")
        require(row["project"]==2 and row["role"] in ("team","finance","viewer"),"仅允许团队项目的非管理员角色")
        groups[group]=row["role"]
    return groups

def preview(groups,membership):
    """仅预览单一角色。无匹配和冲突均不推断权限。"""
    require(isinstance(membership,list) and all(map(text,membership)),"成员组无效")
    roles={groups[g] for g in membership if g in groups}
    require(len(roles)==1,"无映射或角色冲突")
    return roles.pop()

if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("plan",type=Path)
    args.add_argument("metadata",type=Path)
    opt=args.parse_args()
    groups=validate(json.loads(opt.plan.read_text()),json.loads(opt.metadata.read_text()))
    print("本地接入计划校验通过，映射数",len(groups),"。未启用登录。")
