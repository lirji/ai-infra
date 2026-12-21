"""独立秒级采样管理心跳和推理入口，不保存响应、认证头或项目明细。"""
import argparse
import base64
import concurrent.futures
import http.client
import json
import os
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path


AUTH_STOP=frozenset(("http_401","http_403","http_429"))


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_local(port,path,headers=None,limit=8192,*,expected_edge=None):
    """固定回环，禁止代理、重定向和无限响应，异常不回显正文。"""
    if type(port) is not int or not 0<port<=65535 or not path.startswith("/"):
        raise ValueError("非本机请求")
    req=urllib.request.Request(f"http://127.0.0.1:{port}"+path,headers=headers or {})
    client=urllib.request.build_opener(urllib.request.ProxyHandler({}),LocalOnly())
    with client.open(req,timeout=1.5) as response:
        if expected_edge is not None and response.headers.get_all("X-Nexus-Edge")!=[expected_edge]:
            raise ValueError("管理入口未到达预期进程")
        raw=response.read(limit+1)
    if len(raw)>limit:
        raise ValueError("响应超限")
    return json.loads(raw)


def credential_name():
    # 只相信本机部署标记。远端响应和 401 都不能触发账号升级。
    return "ADMIN_PASSWORD" if Path(".local/nexus-sso/enabled").is_file() else "TEAM_PASSWORD"


def check_sso(sso):
    """实际入口和预热进程都必须与本机登录方式匹配。"""
    key=credential_name()
    if not isinstance(sso,dict) or type(sso.get("enabled")) is not bool:
        raise ValueError("登录方式无效")
    local_sso=key=="ADMIN_PASSWORD"
    if local_sso:
        if not (sso["enabled"] and sso.get("primary")=="casdoor" and sso.get("client")=="nexus-console"
                and sso.get("issuer")=="http://127.0.0.1:18190"):
            raise ValueError("本机登录配置不一致")
    elif sso.get("primary")=="casdoor":
        raise ValueError("本机登录配置不一致")
    return local_sso


def pulse_header(port=19204,*,expected_edge=None):
    """沿用滚动检查账号，验证部署模式后只向固定入口发送心跳读取请求。"""
    if port not in (19104,19204):
        raise ValueError("非本机控制台")
    return login_header(read_local(port,"/admin/v1/sso",expected_edge=expected_edge))


def login_header(sso):
    """只使用本机指定的登录方式，服务端响应不能切换到其他凭据。"""
    local_sso=check_sso(sso)
    secret=os.environ.get("ADMIN_PASSWORD" if local_sso else "TEAM_PASSWORD")
    if not secret:
        raise ValueError("未加载心跳凭据")
    pair=("admin:" if local_sso else "team:")+secret
    return {"Authorization":"Basic "+base64.b64encode(pair.encode()).decode(),"X-Nexus":"console"}


def pulse_status(data,detail):
    """直接核验进程和通过站点核验共用严格的策略、预算类型约束。"""
    policy=data["policy"]
    version,ack=policy["version"],policy["ack"]
    if type(version) is not int or type(ack) is not int:
        raise ValueError("策略版本无效")
    result=dict(status="ok" if version==ack>0 else "unsynced")
    if detail:
        if type(data.get("billingActive")) is not bool:
            raise ValueError("预算状态无效")
        result.update(version=version,ack=ack,billing=data["billingActive"])
    return result


def probe(kind,header,*,native=False,detail=False,expected_edge=None):
    start=time.monotonic()
    result={}
    port=19104 if native else 19204
    try:
        if kind=="pulse":
            data=read_local(port,"/admin/v1/projects/2/pulse",header,expected_edge=expected_edge)
            result=pulse_status(data,detail)
            status=result.pop("status")
        else:
            data=read_local(19120 if native else 19220,"/ready")
            status="ok" if type(data) is int and data>=2 else "single" if type(data) is int and data==1 else "invalid"
    except urllib.error.HTTPError as exc:
        status="http_"+str(exc.code)
        exc.close()
    except (OSError,ValueError,KeyError,TypeError,http.client.HTTPException) as exc:
        status=type(exc).__name__
    return dict(result,status=status,ms=round((time.monotonic()-start)*1000))


def run(seconds=86400, *, post_upgrade=False, output=None):
    os.umask(0o077)
    path=output or Path(".local/post-upgrade.jsonl" if post_upgrade else ".local/availability.jsonl")
    # 凭据失效或锁定时停止，避免重复登录；已有窗口只读保留。
    if path.exists():
        raise FileExistsError(path)
    header=pulse_header()
    os.environ.pop(credential_name(),None)
    initial=probe("pulse",header)
    if initial["status"] in AUTH_STOP:
        raise RuntimeError("心跳认证失败或被限流，未创建采样文件")
    with path.open("x") as out:
        sample_window(out,header,seconds)


def sample_window(out,header,seconds):
    # 每秒启动一轮，允许 1.5 秒超时跨过下一个采样点。最多两轮在途，按开始顺序落盘。
    pending=deque()

    def commit():
        stamp,jobs=pending.popleft()
        row={k:v.result() for k,v in jobs.items()}
        print(json.dumps(dict(time=stamp,**row)),file=out,flush=True)
        if row["pulse"]["status"] in AUTH_STOP:
            raise RuntimeError("心跳认证失败或被限流，已停止采样")

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            start=time.monotonic()
            stamp=datetime.now(timezone.utc).isoformat()
            jobs={name:pool.submit(probe,name,header) for name in ("ready","pulse")}
            pending.append((stamp,jobs))
            # 连续慢响应时施加背压，保留真实缺口，不补造历史采样。
            if len(pending)==2:
                commit()
            tick=min(start+1,end)
            _,unfinished=concurrent.futures.wait(jobs.values(),timeout=max(0,tick-time.monotonic()))
            if not unfinished:
                commit()
            time.sleep(max(0,tick-time.monotonic()))
        while pending:
            commit()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--post-upgrade",action="store_true",help="另建升级后验收窗口，不覆盖原始记录")
    run(post_upgrade=parser.parse_args().post_upgrade)
