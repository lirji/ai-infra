"""在同一隔离环境按分钟核对四个入口，遇到缺样、差异或依赖故障停止并保留脱敏结果。"""
import json
import time
from check import call


def sample(api, project, root, duration, renew, probe):
    period = 60 if duration == 86400 else 5
    expected = {"bootstrap", "tenancy", "overview", "live"}
    started = time.time()
    refreshed = 0
    audit = root / "control.log"
    with (root / "monitor.jsonl").open("x", buffering=1) as report, audit.open() as log:
        for index in range(duration // period + 1):
            due = started + index * period
            time.sleep(max(0, due - time.time()))
            now = time.time()
            if abs(now - due) > 30 or probe.poll() is not None:
                raise RuntimeError("持续对照缺样或授权进程中断")
            if now - refreshed >= 1800:
                bearer = renew()
                refreshed = now
            log.seek(0, 2)
            response = call(api + "/session?bootstrap=true", {}, bearer, raw=True)
            auth = {"Authorization": "Nexus " + json.load(response)["id"],
                    "Cookie": response.headers["Set-Cookie"].split(";")[0], "X-Nexus": "console"}
            projects = call(api + "/tenancy", headers=auth)["projects"]
            assert [p["id"] for p in projects if "MONITOR" in p["permissions"]] == [project]
            call(api + f"/projects/{project}/overview", headers=auth)
            call(api + f"/projects/{project}/ops/live", headers=auth)
            rows = decisions(log)
            report.write(json.dumps({"timestamp": now, "index": index, "checks": rows}) + "\n")
            if len(rows) != 4 or {r["route"] for r in rows if r["result"] == "match"} != expected:
                raise RuntimeError("对照发现差异或缺少决定")
            print("MONITOR", index, "elapsed", round(now-started), "seconds", flush=True)
        # 保持原来针对单次授权的撤权断言，长稳改用当前会话核对中央结果。
        probe.communicate(input=b"\x01", timeout=30)
        if probe.returncode != 0:
            raise RuntimeError("中央撤权失败")
        call(api + f"/projects/{project}/overview", headers=auth)
        revoked = decisions(log)
        if [(r["route"], r["result"]) for r in revoked] != [("overview", "local_only")]:
            raise RuntimeError("未确认中央撤权后的预期差异")
        # 先暂存撤权凭据，父脚本回收完成后才将其标记为最终结果。
        with (root / "monitor-revoked.tmp").open("x") as proof:
            json.dump(dict(run=root.name, duration=duration, rounds=index+1, last=now,
                           route="overview", result="local_only"),proof)
        print("PASS MONITOR observation and revoke", duration, "seconds", flush=True)


def decisions(log):
    rows = []
    for line in log:
        if "monitor-shadow route=" not in line:
            continue
        pairs = dict(item.split("=", 1) for item in line.split("monitor-shadow ", 1)[1].split() if "=" in item)
        rows.append({key: pairs[key] for key in ("route", "result", "micros")})
    return rows
