"""隔离网络内使用真实 Web 进程检查重载、配置错误及入口不变。"""
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile


def verify(path):
    name="nexus-reload-"+secrets.token_hex(8)
    conf=path/"deploy/docker/nginx.conf"
    stream=path/"deploy/sso/identity.stream"
    for filename in (conf,stream):
        filename.parent.mkdir(parents=True)
        shutil.copyfile(filename.relative_to(path),filename)
        filename.chmod(0o644)
    site=path/"site"
    site.mkdir()
    site.chmod(0o755)
    (site/"index.html").write_text("ready")
    (site/"index.html").chmod(0o644)
    path.joinpath("compose.yaml").write_text("""services:
  web:
    image: nginx:1.27-alpine
    network_mode: none
    extra_hosts: ["host.docker.internal:127.0.0.1"]
    user: "10001"
    logging: {driver: none}
    volumes:
      - ./deploy/docker/nginx.conf:/etc/nginx/nginx.conf:ro
      - ./deploy/sso/identity.stream:/etc/nginx/nexus/identity.stream:ro
      - ./site:/app:ro
    entrypoint: ["nginx","-g","daemon off;"]
    healthcheck:
      test: ["CMD","wget","-qO-","http://127.0.0.1:8080/"]
      interval: 1s
      retries: 3
""")
    script=Path("deploy/docker/web-reload.sh").resolve(strict=True)
    def run(command,expect_failure=False):
        cmd=["bash","-euo","pipefail","-c",
            'compose(){ docker compose -p "'+name+'" "$@"; }; . "$1"; '+command,
            "fixture",str(script)]
        result=subprocess.run(cmd,cwd=path,capture_output=True,text=True,timeout=75)
        if expect_failure:
            assert result.returncode!=0 and "unknown directive" in result.stderr,result
        elif result.returncode:
            raise RuntimeError(result.stderr)
        return result.stdout.strip()
    try:
        run("compose up --no-deps -d --wait --wait-timeout 20 web")
        before=run("compose ps -q web")
        assert before
        worker="compose exec -T web cat /proc/1/task/1/children"
        old=run(worker)
        assert "原容器已重载" in run("web_preflight; web_activate")
        assert run("compose ps -q web")==before and old!=run(worker)
        # 挂载文件语法错误，拒绝发布时旧 worker 仍继续接流。
        with conf.open("a") as out:
            out.write("invalid_fixture on;\n")
        run("web_preflight; web_activate",expect_failure=True)
        assert run("compose ps -q web")==before
        assert run("compose exec -T web wget -qO- http://127.0.0.1:8080/")=="ready"
        print("PASS Nginx reload, config rejection and original container continuity")
    finally:
        run("compose down --timeout 4")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        verify(Path(folder))
