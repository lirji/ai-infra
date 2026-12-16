"""独立秒级采样管理心跳和推理入口，不保存响应、认证头或项目明细。"""
import argparse
import base64
import concurrent.futures
import json
import os
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def probe(kind, header):
    start=time.monotonic()
    url=("http://127.0.0.1:19204/admin/v1/projects/2/pulse" if kind=="pulse"
         else "http://127.0.0.1:19220/ready")
    req=urllib.request.Request(url,headers=header if kind=="pulse" else {})
    try:
        client=urllib.request.build_opener(urllib.request.ProxyHandler({}),LocalOnly())
        with client.open(req,timeout=1.5) as response:
            data=json.loads(response.read(8192))
        if kind=="pulse":
            policy=data["policy"]
            status="ok" if policy["version"]==policy["ack"]>0 else "unsynced"
        else:
            status="ok" if type(data) is int and data>=2 else "single" if type(data) is int and data==1 else "invalid"
    except urllib.error.HTTPError as exc:
        status="http_"+str(exc.code)
        exc.close()
    except (OSError,ValueError,KeyError,TypeError) as exc:
        status=type(exc).__name__
    return dict(status=status,ms=round((time.monotonic()-start)*1000))


def run(seconds=86400, *, post_upgrade=False, output=None):
    os.umask(0o077)
    header={"Authorization":"Basic "+base64.b64encode(("team:"+os.environ.pop("TEAM_PASSWORD")).encode()).decode(),
            "X-Nexus":"console"}
    path=output or Path(".local/post-upgrade.jsonl" if post_upgrade else ".local/availability.jsonl")
    with path.open("x") as out:
        sample_window(out,header,seconds)


def sample_window(out,header,seconds):
    # 每秒启动一轮，允许 1.5 秒超时跨过下一个采样点。最多两轮在途，按开始顺序落盘。
    pending=deque()

    def commit():
        stamp,jobs=pending.popleft()
        row={k:v.result() for k,v in jobs.items()}
        print(json.dumps(dict(time=stamp,**row)),file=out,flush=True)
        if row["pulse"]["status"] in {"http_401","http_403"}:
            raise RuntimeError("探针账号授权失效，已停止采样")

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
