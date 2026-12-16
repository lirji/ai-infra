"""用本机真实管理入口核对新旧登录协议、用户隔离和会话撤销。"""
import base64
import http.cookiejar
import json
import os
import urllib.error
import urllib.request


def check(port, login):
    base = f"http://127.0.0.1:{port}/admin/v1/"
    cookies = http.cookiejar.CookieJar()
    client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))
    password = os.environ[login.upper()+"_PASSWORD"]
    auth = "Basic "+base64.b64encode(f"{login}:{password}".encode()).decode()

    def call(path, method, token, expected=200):
        request = urllib.request.Request(base+path, method=method,
            headers={"Authorization":token, "X-Nexus":"console"})
        try:
            response = client.open(request, timeout=8)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            assert response.status == expected, (port, path, response.status)
            if expected == 200:
                return json.load(response)

    for suffix in ["", "?bootstrap=true"]:
        data = call("session"+suffix, "POST", auth)
        token = "Nexus "+data["id"]
        try:
            if suffix:
                identity = call("tenancy", "GET", token)
                assert identity == data["identity"]
                if port == 19204:
                    for project in identity["projects"]:
                        assert project["permissions"] == sorted(set(project["permissions"]))
                assert identity["login"] == login and identity["platform"] == (login == "admin")
            else:
                assert set(data) == {"id"}
            call("session?bootstrap=true", "POST", token, 403)
        finally:
            call("session", "DELETE", token, 204)
        assert not list(cookies)
        call("tenancy", "GET", token, 401)
    print(port, login, "会话协议与权限一致")


if __name__ == "__main__":
    for port in (19104, 19204):
        for login in ("admin", "team"):
            check(port, login)
