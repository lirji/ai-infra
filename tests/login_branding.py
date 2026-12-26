"""用临时 PostgreSQL 验证登录样式的应用范围、幂等和回退，不连接工作区。"""
import os
import subprocess
from pathlib import Path
import sys
from private_database import temporary_database
from rollup import Database

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/sso"))
from branding import migration


def verify(db):
    db.sql("""
        create table application(owner text, name text, client_id text, organization text,
          signin_html text default '', page_html text default '', form_side_html text default '',
          header_html text default '', logo varchar(200) default '', logo_dark varchar(200) default '',
          form_css text default '', form_css_mobile text default '', footer_html text default '');
        insert into application(owner,name,client_id,organization)
          values ('admin','nexus-console','nexus-console','nexus'),('admin','other','other','nexus');
    """)
    db.sql(migration())
    db.sql(migration())
    assert db.sql("select name from application where logo<>''") == "nexus-console"
    assert db.sql("select form_css=form_css_mobile and form_css like '%NexusAI%' from application where name='nexus-console'") == "t"
    db.sql(migration(True))
    db.sql(migration(True))
    assert db.sql("select count(*) from application where concat(logo,logo_dark,form_css,form_css_mobile,footer_html)<>''") == "0"
    for column in ("logo", "signin_html", "client_id"):
        db.sql(f"update application set {column}='custom' where name='nexus-console'")
        result = subprocess.run(db.cmd, input=migration(), env=db.env, capture_output=True, text=True, timeout=15)
        assert result.returncode == 3, column
        assert db.sql(f"select {column} from application where name='nexus-console'") == "custom"
        db.sql(f"update application set {column}='' where name='nexus-console'")


if __name__ == "__main__":
    os.environ.setdefault("NEXUS_TEST_PG_BIN", str(ROOT / ".local/private-pg/package/native/bin"))
    with temporary_database() as private:
        verify(Database(private))
    print("PASS Casdoor branding scope, rollback and configuration conflicts")
