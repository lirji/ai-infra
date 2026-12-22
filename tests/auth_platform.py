"""使用 auth-platform 自带的专用 PostgreSQL、Casdoor 和治理启动器。禁止连接共享实例。"""
import base64
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid
import time
import signal
from urllib.parse import urlencode

from check import call
from enterprise import ready
from private_database import isolated, temporary_database


def load(source, name):
    spec = importlib.util.spec_from_file_location(name, source / "deploy" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def renew_business(fixture, spec):
    """只重新登录当前业务成员。六组客户端的兼容性与负例已在预检验证。"""
    if fixture.BASE != "http://localhost:18090" or fixture.REDIRECT != "http://127.0.0.1:19258/":
        raise RuntimeError("续期只允许隔离试点")
    client, user = spec["clients"]["business"]["name"], spec["users"]["internal"]
    verifier, nonce = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = dict(clientId=client, responseType="code", redirectUri=fixture.REDIRECT, scope="openid",
                  state=secrets.token_urlsafe(24), nonce=nonce, code_challenge_method="S256", code_challenge=challenge)
    code = fixture.request("login?" + urlencode(params),
                           dict(type="code", organization=spec["organization"], username=user["name"],
                                password=user["password"], application=client, signinMethod="Password")).get("data")
    if not isinstance(code, str) or not code:
        raise RuntimeError("未取得业务授权码")
    reply = fixture.request("login/oauth/access_token",
                            dict(grant_type="authorization_code", client_id=client, code=code,
                                 code_verifier=verifier, redirect_uri=fixture.REDIRECT), form=True)
    # 与预检一样核对本次 nonce。实际身份、签名和权限仍由控制面和中央服务逐请求复核。
    token = reply.get("access_token")
    parts = str(reply.get("id_token")).split(".")
    if not isinstance(token, str) or not token or token==reply.get("id_token") or len(parts)!=3:
        raise RuntimeError("业务令牌字段无效")
    claims = json.loads(base64.urlsafe_b64decode(parts[1]+"==="))
    if not isinstance(claims, dict) or claims.get("nonce")!=nonce:
        raise RuntimeError("业务登录 nonce 不匹配")
    return {"Authorization": "Bearer " + token, "X-Nexus": "console"}


def observation_database(root, instance):
    """治理服务和专用库都在主机回环上，避免每条 SQL 经 Docker Desktop 转发。"""
    port, admin_password = instance
    suffix = secrets.token_hex(6)
    database, role = "auth_gov_p1_test_" + suffix, "auth_gov_p1_" + suffix
    password = secrets.token_urlsafe(36)
    # 仅初始化刚启动的临时实例。治理进程只得到本库所有者，不能创建其他库或角色。
    psql = shutil.which("psql") or "/opt/homebrew/opt/libpq/bin/psql"
    subprocess.run([psql, "-Xq", "-h", "127.0.0.1", "-p", str(port), "-U", "nexus",
                    "-d", "postgres", "-v", "ON_ERROR_STOP=1"],
                   input=f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '{password}';\n"
                         f"CREATE DATABASE {database} OWNER {role};\n",
                   text=True, capture_output=True, check=True, timeout=20,
                   env=dict(PATH=os.environ["PATH"], PGPASSWORD=admin_password))
    path = root / "governance.properties"
    with path.open("x") as config:
        config.write(f"jdbc.url=jdbc:postgresql://127.0.0.1:{port}/{database}\n"
                     f"jdbc.username={role}\njdbc.password={password}\n")
    return path, port


def reserve_preflight(directory, stack):
    """与手动栈操作及定时评测按同一顺序争锁。仅在采样开始前等待，释放由 ExitStack 兜底。"""
    deadline = time.monotonic() + 900
    for name in ("business-watch.lock", "business-stack.lock"):
        lock = stack.enter_context((directory / name).open("a"))
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("业务评测仍在运行，未进入授权预检") from None
                time.sleep(1)


def main(instance=None, preflight=None):
    os.umask(0o077)
    source = Path(os.environ["AUTH_PLATFORM_SOURCE"]).resolve()
    root = Path(os.environ["NEXUS_PILOT_DIR"]).resolve()
    smoke = load(source, "governance-context-smoke")
    fixture = load(source, "governance-casdoor-fixture")
    jar, = (source / "auth-platform-server/target").glob("auth-platform-server-*.jar")
    if instance:
        db_path, port = observation_database(root, instance)
    else:
        db_path, port = root / "database.properties", int(os.environ["NEXUS_PILOT_DB_PORT"])
    db = smoke.read_private(db_path)
    runtime = json.loads((root / "casdoor-isolated/runtime-result.json").read_text())
    assert runtime["base"] == smoke.ISSUER == "http://localhost:18090"
    assert runtime["version"] == "v4.11.0" and not runtime["shared_instance_modified"]
    assert db.startswith(f"jdbc.url=jdbc:postgresql://127.0.0.1:{port}/auth_gov_p1_test_")
    patched = os.getenv("NEXUS_CASDOOR_CALLBACK_IMAGE")
    if patched:
        assert runtime["image"] == patched and runtime["revision"].startswith("nexus-u1-")
    ops = root / "casdoor-isolated/management-client.json"
    admin = json.loads(smoke.read_private(ops))
    run = Path(tempfile.mkdtemp(dir=root, prefix="probe-"))
    audit_log = root / "control.log"
    # 独立新组织注册控制台实际回调。旧平台测试应用不做原地修改。
    fixture.REDIRECT = "http://127.0.0.1:19258/"
    sys.argv = ["fixture", "--directory", str(run), "--base", smoke.ISSUER,
                "--management-config", str(ops), "--phase", "code-flow" if patched else "tokens"]
    with (run / "fixture.log").open("x") as log, contextlib.redirect_stdout(log):
        fixture.main()
    if patched:
        flow = json.loads((run / "code-flow-probe.json").read_text())
        assert {item["defect"] for item in flow if item["rejected"]} == {"wrong-redirect", "wrong-verifier", "reused-code"}
        print("PASS Casdoor callback binding, PKCE and single-use code", flush=True)
    spec = json.loads(smoke.read_private(run / "casdoor.json"))
    tokens = json.loads(smoke.read_private(run / "tokens.json"))
    client, user = spec["clients"]["business"], spec["users"]["internal"]
    org, service = spec["organization"], secrets.token_urlsafe(48)
    tenant, member = str(uuid.uuid4()), str(uuid.uuid4())
    authority = {"read-timeout-ms": 2500, "issuer": smoke.ISSUER, "jwks.uri": smoke.ISSUER + "/.well-known/jwks",
                 "audience": client["name"], "client.id": client["name"], "client.secret": client["secret"],
                 "version-probe.client.id": admin["client_id"], "version-probe.client.secret": admin["client_secret"]}
    server = {"service.count": 1, "service.1.id": "ai-infra-control", "service.1.application-id": "ai-infra",
              "service.1.environment": "isolated", "service.1.operation": "context.resolve",
              "service.1.credential-sha256": hashlib.sha256(service.encode()).hexdigest()}
    server.update({"service.1.user." + key: value for key, value in authority.items()})
    graph = os.getenv("NEXUS_SCOPE_GRAPH")
    observe = int(os.getenv("NEXUS_OBSERVE_SECONDS", "0"))
    if observe:
        assert patched and graph and observe in (5, 86400)
        def stop_observation(*_):
            raise SystemExit("停止隔离对照")
        signal.signal(signal.SIGTERM, stop_observation)
        (root / "observe.pid").write_text(str(os.getpid()))
    if graph:
        graph_url = "http://" + graph
        graph_key = smoke.read_private(root / "graph.env").strip().split("=", 1)[1]
        schema = (source / "auth-platform-core/src/main/resources/schemas/governance-p3.zed").read_text()
        call(graph_url + "/v1/schema/write", {"schema": schema}, {"Authorization": "Bearer " + graph_key})
        server.update({"graph.http": graph_url, "graph.key": graph_key, "scope.graph.http": graph_url,
                       "scope.graph.key": graph_key, "access.check.callers": "ai-infra-control",
                       "scope.check.callers": "ai-infra-control", "scope.owner.ai-infra": "ai_infra_project"})
    smoke.private(run / "server.properties", db + smoke.props(server))

    def command(cli, action, config, fields):
        filename = run / (action + ".properties")
        smoke.private(filename, smoke.props(fields))
        with (run / (action + ".log")).open("x") as log:
            subprocess.run(["java", "-Dloader.main=com.lrj.authz.governance.cli." + cli, "-cp", str(jar),
                            "org.springframework.boot.loader.launch.PropertiesLauncher", action, str(config),
                            str(filename)], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=40)

    command("GovernanceCli", "bootstrap", db_path, {
        "command.id": str(uuid.uuid4()), "operator.ref": "nexus-pilot", "tenant.id": tenant,
        "tenant.code": "nexus-" + tenant, "principal.id": str(uuid.uuid4()), "issuer": smoke.ISSUER,
        "subject": user["id"], "membership.id": member, "valid.from": "2020-01-01T00:00:00Z",
        "source.system": "ai-infra", "source.tenant.ref": tenant, "source.subject.ref": "internal"})
    for key in ("DB", "ADMIN", "TEAM"):
        os.environ[key + "_PASSWORD"] = secrets.token_hex(20)
    jvm = "-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"
    settings = dict(JAVA_TOOL_OPTIONS=jvm, NEXUS_OIDC_MODE="auth-platform-pilot", NEXUS_OIDC_CLIENT=client["name"],
                    NEXUS_OIDC_AUDIENCE=client["name"], NEXUS_OIDC_ISSUER=smoke.ISSUER,
                    NEXUS_AUTH_SESSION_KEYS="pilot:" + base64.b64encode(secrets.token_bytes(32)).decode(),
                    NEXUS_AUTH_ORG=org, NEXUS_AUTH_TENANT=tenant, NEXUS_AUTH_SERVICE_TOKEN=service,
                    NEXUS_AUTH_URL="http://127.0.0.1:18091")

    control_jar = root / "runner/control.jar" if graph else Path("control/target/control-1.0-SNAPSHOT.jar")
    if graph:
        settings["NEXUS_AUTH_MONITOR_SHADOW"] = "lab"

    # 只接受本次临时 PostgreSQL 的回环地址及随机口令。
    pg = {}
    def bind_database(port, password):
        pg.update(PGPORT=str(port), PGPASSWORD=password)

    def sql(statement):
        assert pg
        psql = shutil.which("psql") or "/opt/homebrew/opt/libpq/bin/psql"
        return subprocess.check_output([psql, "-XAtq", "-h", "127.0.0.1", "-U", "nexus", "-d", "postgres",
                                        "-v", "ON_ERROR_STOP=1"], input=statement, text=True,
                                       env=dict(pg, PATH=os.environ["PATH"]), timeout=10).strip()

    @contextlib.contextmanager
    def peer(enforce=False):
        # 第二节点共用临时主库。旧密钥仅用于读取，新会话使用另一版本写入。
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {name: os.environ[name] for name in ("PATH", "HOME", "ADMIN_PASSWORD", "TEAM_PASSWORD",
                                                   "VIEWER_PASSWORD", "FINANCE_PASSWORD")}
        env.update(settings, DB_PASSWORD=pg["PGPASSWORD"], CONTROL_SERVICE_TOKEN=secrets.token_hex(32),
                   NEXUS_PROVIDER="openai")
        env["NEXUS_AUTH_SESSION_KEYS"] = "next:" + base64.b64encode(secrets.token_bytes(32)).decode() + "," + settings["NEXUS_AUTH_SESSION_KEYS"]
        url = f"http://127.0.0.1:{port}"
        if enforce:
            env["NEXUS_AUTH_MONITOR_ENFORCE"] = env.pop("NEXUS_AUTH_MONITOR_SHADOW")
        with (run / ("enforce.log" if enforce else "second.log")).open("x") as log:
            node = subprocess.Popen(["java", "-Xmx192m", "-jar", str(control_jar),
                                     f"--server.port={port}",
                                     f"--spring.datasource.url=jdbc:postgresql://127.0.0.1:{pg['PGPORT']}/postgres"],
                                    env=env, stdout=log, stderr=log)
            try:
                ready(url + "/actuator/health", node)
                yield url + "/admin/v1"
            finally:
                smoke.stop(node)

    def verify_rotation(api, local, bearer):
        with peer() as second:
            call(second + "/identity", headers=local)
            session = call(second + "/session?bootstrap=true", {}, bearer, raw=True)
            rotated = {"Authorization": "Nexus " + json.load(session)["id"],
                       "Cookie": session.headers["Set-Cookie"].split(";")[0]}
            call(api + "/identity", headers=rotated, status=503)
            call(second + "/identity", headers=rotated)
            assert sql("select count(*) from console_session_proof where key_id='next'") == "1"
        print("PASS cross-node session, rotation, missing-key denial and recovery", flush=True)

    def verify_pilot(base):
        if not observe:
            return exercise(base)
        from monitor_diagnostics import snapshot, failure
        api = base + "/admin/v1"
        start = snapshot(api)
        try:
            return exercise(base)
        except Exception as error:
            if not (root / "monitor-duration").exists():
                with (root / "monitor-preflight.json").open("x") as out:
                    json.dump(dict(failure(error, start, snapshot(api)), duration=observe), out)
            raise

    def exercise(base):
        api = base + "/admin/v1"
        admin_auth = base64.b64encode(("admin:" + os.environ["ADMIN_PASSWORD"]).encode()).decode()
        headers = {"Authorization": "Basic " + admin_auth, "X-Nexus": "console"}
        bearer = {"Authorization": "Bearer " + tokens["business"]["access_token"], "X-Nexus": "console"}
        assert set(call(api + "/sso")) == {"enabled", "issuer", "client", "scope"}
        call(api + "/identity", headers=bearer, status=401)
        project = call(api + "/tenancy", dict(code="lab", title="试点", project="试点项目", budget=1), headers)["project"]
        grant = dict(action="FEDERATE", version=1, role="VIEWER", login="external", subject=user["id"])
        assert "password" not in call(api + "/tenancy/lab", grant, headers)
        for token in (tokens["business"]["id_token"], tokens["management"]["access_token"]):
            call(api + "/identity", headers={"Authorization": "Bearer " + token}, status=401)
        assert call(api + "/identity", headers=bearer)["login"] == "external"
        session = call(api + "/session?bootstrap=true", {}, bearer, raw=True)
        cookie = session.headers["Set-Cookie"]
        assert 299 <= int(cookie.split("Max-Age=")[1].split(";")[0]) <= 300
        sid = json.load(session)["id"]
        local = {"Authorization": "Nexus " + sid, "Cookie": cookie.split(";")[0], "X-Nexus": "console"}
        assert sql("select count(*) from console_session_proof where key_id='pilot' and octet_length(nonce)=12") == "1"
        encrypted = bytes.fromhex(sql("select encode(ciphertext,'hex') from console_session_proof"))
        assert tokens["business"]["access_token"].encode() not in encrypted
        # 直接在隔离库模拟损坏的认证标签，拒绝后恢复原密文验证会话可继续使用。
        flip = "update console_session_proof set ciphertext=set_byte(ciphertext,0,get_byte(ciphertext,0) # 1)"
        sql(flip)
        call(api + "/identity", headers=local, status=401)
        sql(flip)
        call(api + "/projects/1/overview", headers=local, status=403)
        call(api + f"/projects/{project}/overview", headers=local)
        call(api + f"/projects/{project}/keys", {}, local, 403)
        if observe:
            verify_scope(api, None, local, bearer, headers, project)
            return
        verify_rotation(api, local, bearer)
        if graph:
            with peer(enforce=True) if patched else contextlib.nullcontext(None) as strict:
                verify_scope(api, strict, local, bearer, headers, project)
        verify_browser(base, api, local, bearer, headers, project)

    def verify_scope(api, strict, local, bearer, headers, project):
        if strict:
            # 未发布目录时，对照节点仍按本地决定，强制节点不得使用历史允许结果。
            call(strict + f"/projects/{project}/overview", headers=local, status=503)
            call(strict + "/tenancy", headers=local, status=503)
        runner = root / "runner"
        with (run / "scope.log").open("x") as log:
            marker = run / "granted"
            probe = subprocess.Popen(["java", "-cp", f"{runner}:{runner}/sdk.jar:{runner}/BOOT-INF/lib/*",
                            "ai.nexus.ProjectScopeProbe", str(run / "server.properties"), str(project), str(marker)],
                           env=dict(PATH=os.environ["PATH"], HOME=os.environ["HOME"], JAVA_TOOL_OPTIONS=jvm,
                                    NEXUS_OBSERVE_SECONDS=str(observe), PILOT_TENANT=tenant, PILOT_MEMBER=member, PILOT_SERVICE=service,
                                    PILOT_OWNER=spec["users"]["external"]["id"],
                                    PILOT_USER=tokens["business"]["access_token"]),
                           stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.PIPE)
            try:
                for _ in range(450):
                    if marker.exists() or probe.poll() is not None:
                        break
                    time.sleep(.1)
                assert marker.exists(), "项目授权未就绪"
                if observe:
                    from monitor_observation import sample
                    # 放锁后才建立全天采样时钟，正式窗口不暂停、不跳过任何轮次。
                    if observe == 86400:
                        preflight.close()
                    sample(api, project, root, observe, lambda: renew_business(fixture, spec), probe)
                    return
                before = call(api + "/tenancy", headers=local)
                call(api + f"/projects/{project}/overview", headers=local)
                call(api + f"/projects/{project}/ops/live", headers=bearer)
                call(api + "/session?bootstrap=true", {}, bearer)
                if strict:
                    assert call(strict + "/tenancy", headers=local) == before
                    call(strict + f"/projects/{project}/overview", headers=local)
                    call(strict + f"/projects/{project}/ops/live", headers=bearer)
                    call(strict + "/session?bootstrap=true", {}, bearer)
                    call(strict + f"/projects/{project}/overview", headers=headers, status=403)
                    admin = call(strict + "/tenancy", headers=headers)["projects"]
                    assert "MONITOR" not in next(p for p in admin if p["id"] == project)["permissions"]
                    assert call(strict + f"/projects/{project}", headers=headers)["projects"] == admin
                    assert any(p["tenant"] != "lab" and "MONITOR" in p["permissions"] for p in admin)
                # 专用库暂时将本地授权推迟，中央仍允许，旧会话和 Bearer 都不能越权。
                member_row = " where tenant='lab' and login='external'"
                assert sql("select starts is null from tenant_member" + member_row) == "t"
                sql("update tenant_member set starts=now()+interval '1 hour'" + member_row)
                try:
                    call(api + f"/projects/{project}/overview", headers=local, status=403)
                    call(api + f"/projects/{project}/ops/live", headers=bearer, status=403)
                    if strict:
                        call(strict + f"/projects/{project}/overview", headers=local, status=403)
                        assert not call(strict + "/tenancy", headers=local)["projects"]
                    assert not call(api + "/tenancy", headers=local)["projects"]
                    call(api + "/session?bootstrap=true", {}, bearer, status=403)
                finally:
                    sql("update tenant_member set starts=null" + member_row)
                probe.communicate(input=b"\x01", timeout=30)
                assert probe.returncode == 0
            finally:
                if probe.poll() is None:
                    smoke.stop(probe)
        if strict:
            call(strict + f"/projects/{project}/overview", headers=local, status=403)
            call(strict + f"/projects/{project}/ops/live", headers=bearer, status=403)
            call(strict + "/session?bootstrap=true", {}, bearer, status=403)
            assert not call(strict + "/tenancy", headers=local)["projects"]
            print("PASS enforced MONITOR intersection, stale session, Basic denial and tenant isolation", flush=True)
        # 中央撤权不应改写本地试点角色，本阶段只对照两边结果。
        call(api + f"/projects/{project}/overview", headers=local)
        assert call(api + "/tenancy", headers=local) == before
        audit = audit_log.read_text()
        for route in ("tenancy", "overview", "live", "bootstrap"):
            assert f"monitor-shadow route={route} result=match" in audit, route
            assert f"monitor-shadow route={route} result=central_only" in audit, route
        for route in ("tenancy", "overview"):
            assert f"monitor-shadow route={route} result=local_only" in audit, route
        # 目录发布前的请求已在本地成功，依赖失败不得被统计为双方一致。
        assert "monitor-shadow route=overview result=unavailable" in audit
        assert service not in audit and tokens["business"]["access_token"] not in audit
        print("PASS live MONITOR comparison on session and bearer, bootstrap, list and details", flush=True)
        print("PASS SDK scope plan, cross-tenant denial, central revoke and unchanged local decision", flush=True)

    def verify_browser(base, api, local, bearer, headers, project):
        print("PASS central identity, explicit binding, token purpose, audience, project, key denial, session TTL", flush=True)
        env = dict(JAVA_TOOL_OPTIONS=jvm, PATH=os.environ["PATH"], HOME=os.environ["HOME"], NEXUS_CONTROL_PORT=base.split(":")[-1])
        with (run / "edge.log").open("x") as log:
            edge = subprocess.Popen(["java", "-Xmx192m", "-jar", "edge/target/edge-1.0-SNAPSHOT.jar",
                                     "--server.port=19259"], env=env, stdout=log, stderr=log)
            try:
                ready("http://127.0.0.1:19259/actuator/health", edge)
                subprocess.run(["node", "enterprise-test.mjs"], cwd="nexus-console", check=True, timeout=100,
                               env=dict(env, SSO_CASDOOR_USER=user["name"], SSO_PASSWORD=user["password"],
                                        SSO_PROJECT=str(project), ADMIN_PASSWORD=os.environ["ADMIN_PASSWORD"]))
            finally:
                smoke.stop(edge)
        call(api + f"/projects/{project}/overview", headers=local, status=403)
        smoke.private(run / "lifecycle.properties", db + smoke.props({
            "lifecycle.operator-ref": "nexus-pilot", "lifecycle.scope": tenant}))
        # 保留另一份未复核会话区分明确停用与治理服务故障。
        peer = call(api + "/session", {}, bearer, raw=True)
        unseen = {"Authorization": "Nexus " + json.load(peer)["id"],
                  "Cookie": peer.headers["Set-Cookie"].split(";")[0]}
        command("LifecycleCli", "suspend-member", run / "lifecycle.properties", {
            "command.id": str(uuid.uuid4()), "target.id": member, "expected.version": 1, "reason": "pilot completed"})
        call(api + "/identity", headers=bearer, status=401)
        call(api + "/identity", headers=local, status=401)
        smoke.stop(governance)
        call(api + "/identity", headers=local, status=401)
        call(api + "/identity", headers=unseen, status=503)
        sql("delete from console_session where subject is not null")
        assert sql("select count(*) from console_session_proof") == "0"
        call(api + "/identity", headers=bearer, status=503)
        call(api + "/identity", headers=headers)
        print("PASS central suspension, governance outage and independent local login")

    try:
        governance = smoke.start(jar, 18091, run / "server.log", config=run / "server.properties",
                                 access=bool(graph), scope=bool(graph))
        # 健康端点就绪不代表签发方、JWKS、治理库及成员映射均已可用。
        # 先使用受控成员核对真实上下文，后续业务请求不做重试。
        context = call(settings["NEXUS_AUTH_URL"] + "/internal/governance/v1/context/resolve",
                       {"tenant_id": tenant}, {"Authorization": "Bearer " + service,
                                              "X-User-Access-Token": tokens["business"]["access_token"]})
        assert context["membership_id"] == member and context["tenant_id"] == tenant
        print("PASS governance context readiness", flush=True)
        isolated(verify_pilot, settings, database_ready=bind_database, control_jar=control_jar, audit_log=audit_log)
    finally:
        for process in smoke.PROCESSES:
            smoke.stop(process)


if __name__ == "__main__":
    if os.environ.get("NEXUS_OBSERVE_SECONDS"):
        with contextlib.ExitStack() as preflight:
            reserve_preflight(Path(__file__).resolve().parents[1] / ".local", preflight)
            with temporary_database() as instance:
                main(instance, preflight)
    else:
        main()
