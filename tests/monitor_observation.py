"""在同一隔离环境按分钟核对四个入口，遇到缺样、差异或依赖故障停止并保留脱敏结果。"""
import json
import os
import time
from check import call
from monitor_diagnostics import snapshot,failure


def sample(api, project, root, duration, renew, probe):
    period = 60 if duration == 86400 else 5
    expected = {"bootstrap", "tenancy", "overview", "live"}
    previous = snapshot(api)
    started = time.time()
    refreshed = None
    audit = root / "control.log"
    (root / "monitor-duration").write_text(str(duration))
    with (root / "monitor.jsonl").open("x", buffering=1) as report, audit.open() as log:
        for index in range(duration // period + 1):
            due = started + index * period
            time.sleep(max(0, due - time.time()))
            now = time.time()
            if abs(now - due) > (30 if duration == 86400 else 2) or probe.poll() is not None:
                raise RuntimeError("持续对照缺样或授权进程中断")
            # 业务接口调用失败时也要留下本轮入口，避免下一分钟只看到缺样。
            # 墙钟用于关联外部事件，单调钟仅测本轮各阶段。失败也不保留正文或异常字符串。
            spans = {}
            route = "renew"
            tick = time.monotonic_ns()
            def finish_stage():
                nonlocal tick
                end = time.monotonic_ns()
                spans[route] = (end - tick) // 1000
                tick = end
            try:
                if refreshed is None or now - refreshed >= 1800:
                    bearer = renew()
                    refreshed = now
                    finish_stage()
                log.seek(0, 2)
                tick = time.monotonic_ns()
                route = "bootstrap"
                response = call(api + "/session?bootstrap=true", {}, bearer, raw=True)
                auth = {"Authorization": "Nexus " + json.load(response)["id"],
                        "Cookie": response.headers["Set-Cookie"].split(";")[0], "X-Nexus": "console"}
                finish_stage()
                route = "tenancy"
                projects = call(api + "/tenancy", headers=auth)["projects"]
                assert [p["id"] for p in projects if "MONITOR" in p["permissions"]] == [project]
                finish_stage()
                route = "overview"
                call(api + f"/projects/{project}/overview", headers=auth)
                finish_stage()
                route = "live"
                call(api + f"/projects/{project}/ops/live", headers=auth)
                finish_stage()
            except (AssertionError, OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
                finish_stage()
                diagnostic=failure(error,previous,snapshot(api))
                if route!="renew":
                    try:
                        for entry in decisions(log):
                            if entry["route"]==route and entry["result"] in {"match","busy","unavailable","local_only","central_only","mixed"}:
                                diagnostic["decision"]=entry["result"]
                                if entry.get("reason"):diagnostic["reason"]=entry["reason"]
                    except (KeyError,ValueError,OSError):
                        pass
                report.write(json.dumps({"timestamp": now, "index": index, "failed_request": route,
                                         "diagnostic":diagnostic,"stage_us": spans}) + "\n")
                raise RuntimeError(f"对照请求未通过 {route}") from None
            rows = decisions(log)
            record={"timestamp": now, "index": index, "checks": rows, "stage_us": spans}
            mismatch=len(rows)!=4 or {r["route"] for r in rows if r["result"]=="match"}!=expected
            if mismatch:
                # 影子判权超时时业务 HTTP 仍可能成功，同样保留本轮计数和并发背景。
                diagnostic=failure(RuntimeError(),previous,snapshot(api))
                try:
                    diagnostic["load_milli"]=round(os.getloadavg()[0]*1000)
                except (AttributeError,OSError):
                    pass  # 主机未提供负载时仍保留判权结果
                record["diagnostic"]=diagnostic
            report.write(json.dumps(record) + "\n")
            if mismatch:
                raise RuntimeError("对照发现差异或缺少决定")
            previous=snapshot(api)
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
        item = {key: pairs[key] for key in ("route", "result", "micros")}
        if pairs.get("reason") in {"connection","timeout","response","dependency","capacity","interrupted"}:
            item["reason"] = pairs["reason"]
        rows.append(item)
    return rows
