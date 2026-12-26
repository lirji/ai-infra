"""只修改本机 nexus-console 的五个展示字段，不重建应用、不读取认证材料。"""
import argparse
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 两列均限制为 200 字符。使用内嵌图标，身份站点不依赖控制台或外部图片服务。
LOGO = ("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 36 36'>"
        "<path fill='%2300a783' d='M2 31V5h8l16 18V5h8v26h-8L10 13v18z'/></svg>")


def appearance():
    css = (HERE / "login.css").read_text(encoding="utf-8")
    return dict(logo=LOGO, logoDark=LOGO, formCss=css, formCssMobile=css,
                footerHtml="<span>Powered by Casdoor</span>")


def migration(restore=False):
    # 原始部署五列均为空字符串。整组比较并锁定目标行，拒绝部分匹配或未知的运营定制。
    fields = appearance()
    names = "logo,logo_dark,form_css,form_css_mobile,footer_html"
    values = ",".join("'" + value.replace("'", "''") + "'" for value in fields.values())
    original = "'','','','',''"
    before, after = (values, original) if restore else (original, values)
    return f"""
BEGIN;
SET LOCAL lock_timeout='3s';
SET LOCAL standard_conforming_strings=on;
DO $branding$
DECLARE
  unchanged boolean;
  installed boolean;
BEGIN
  SELECT ({names}) IS NOT DISTINCT FROM ({before}),
         ({names}) IS NOT DISTINCT FROM ({after})
    INTO STRICT unchanged, installed
    FROM application WHERE owner='admin' AND name='nexus-console'
      AND client_id='nexus-console' AND organization='nexus'
      AND signin_html='' AND page_html='' AND form_side_html='' AND header_html=''
    FOR UPDATE;
  IF installed THEN RETURN; END IF;
  IF NOT unchanged THEN RAISE EXCEPTION '已有其他登录页配置，拒绝覆盖'; END IF;
  UPDATE application SET ({names})=({after})
    WHERE owner='admin' AND name='nexus-console' AND client_id='nexus-console' AND organization='nexus';
END
$branding$;
COMMIT;
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["apply", "restore"])
    args = parser.parse_args()
    subprocess.run(["docker", "--context", "desktop-linux", "compose", "-f", str(HERE / "compose.yaml"),
                    "exec", "-T", "db", "psql", "-Xq", "-v", "ON_ERROR_STOP=1", "-U", "postgres",
                    "-d", "casdoor"], input=migration(args.action == "restore"), text=True,
                   timeout=30, check=True)
    print("NexusAI 登录样式已核对", args.action)
