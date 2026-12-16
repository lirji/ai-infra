"""使用 auth-platform 自带的专用 PostgreSQL、Casdoor 和治理启动器。禁止连接共享实例。"""
import base64
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import uuid

from check import call
from enterprise import ready
from private_database import isolated


def load(source, name):
    spec = importlib.util.spec_from_file_location(name, source / "deploy" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    os.umask(0o077)
    source = Path(os.environ["AUTH_PLATFORM_SOURCE"]).resolve()
    root = Path(os.environ["NEXUS_PILOT_DIR"]).resolve()
    smoke = load(source, "governance-context-smoke")
    fixture = load(source, "governance-casdoor-fixture")
    jar, = (source / "auth-platform-server/target").glob("auth-platform-server-*.jar")
    db = smoke.read_private(root / "database.properties")
    runtime = json.loads((root / "casdoor-isolated/runtime-result.json").read_text())
    assert runtime["base"] == smoke.ISSUER == "http://localhost:18090"
    assert runtime["version"] == "v4.11.0" and not runtime["shared_instance_modified"]
    assert db.startswith("jdbc.url=jdbc:postgresql://127.0.0.1:19468/auth_gov_p1_test_")
    ops = root / "casdoor-isolated/management-client.json"
    admin = json.loads(smoke.read_private(ops))
    run = Path(tempfile.mkdtemp(dir=root, prefix="probe-"))
    # 独立新组织注册控制台实际回调。旧平台测试应用不做原地修改。
    fixture.REDIRECT = "http://127.0.0.1:19258/"
    sys.argv = ["fixture", "--directory", str(run), "--base", smoke.ISSUER,
                "--management-config", str(ops), "--phase", "tokens"]
    with (run / "fixture.log").open("x") as log, contextlib.redirect_stdout(log):
        fixture.main()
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
    smoke.private(run / "server.properties", db + smoke.props(server))

    def command(cli, action, config, fields):
        filename = run / (action + ".properties")
        smoke.private(filename, smoke.props(fields))
        with (run / (action + ".log")).open("x") as log:
            subprocess.run(["java", "-Dloader.main=com.lrj.authz.governance.cli." + cli, "-cp", str(jar),
                            "org.springframework.boot.loader.launch.PropertiesLauncher", action, str(config),
                            str(filename)], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=40)

    command("GovernanceCli", "bootstrap", root / "database.properties", {
        "command.id": str(uuid.uuid4()), "operator.ref": "nexus-pilot", "tenant.id": tenant,
        "tenant.code": "nexus-" + tenant, "principal.id": str(uuid.uuid4()), "issuer": smoke.ISSUER,
        "subject": user["id"], "membership.id": member, "valid.from": "2020-01-01T00:00:00Z",
        "source.system": "ai-infra", "source.tenant.ref": tenant, "source.subject.ref": "internal"})
    for key in ("DB", "ADMIN", "TEAM"):
        os.environ[key + "_PASSWORD"] = secrets.token_hex(20)
    jvm = "-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1"
    settings = dict(JAVA_TOOL_OPTIONS=jvm, NEXUS_OIDC_MODE="auth-platform-pilot", NEXUS_OIDC_CLIENT=client["name"],
                    NEXUS_OIDC_AUDIENCE=client["name"], NEXUS_OIDC_ISSUER=smoke.ISSUER,
                    NEXUS_AUTH_ORG=org, NEXUS_AUTH_TENANT=tenant, NEXUS_AUTH_SERVICE_TOKEN=service,
                    NEXUS_AUTH_URL="http://127.0.0.1:18091")

    def verify_pilot(base):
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
        call(api + "/projects/1/overview", headers=local, status=403)
        call(api + f"/projects/{project}/overview", headers=local)
        call(api + f"/projects/{project}/keys", {}, local, 403)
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
        command("LifecycleCli", "suspend-member", run / "lifecycle.properties", {
            "command.id": str(uuid.uuid4()), "target.id": member, "expected.version": 1, "reason": "pilot completed"})
        call(api + "/identity", headers=bearer, status=401)
        smoke.stop(governance)
        call(api + "/identity", headers=bearer, status=503)
        call(api + "/identity", headers=headers)
        print("PASS central suspension, governance outage and independent local login")

    try:
        governance = smoke.start(jar, 18091, run / "server.log", config=run / "server.properties")
        # 健康端点就绪不代表签发方、JWKS、治理库及成员映射均已可用。
        # 先使用受控成员核对真实上下文，后续业务请求不做重试。
        context = call(settings["NEXUS_AUTH_URL"] + "/internal/governance/v1/context/resolve",
                       {"tenant_id": tenant}, {"Authorization": "Bearer " + service,
                                              "X-User-Access-Token": tokens["business"]["access_token"]})
        assert context["membership_id"] == member and context["tenant_id"] == tenant
        print("PASS governance context readiness", flush=True)
        isolated(verify_pilot, settings)
    finally:
        for process in smoke.PROCESSES:
            smoke.stop(process)


if __name__ == "__main__":
    main()
