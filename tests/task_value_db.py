"""两个独立 JVM 同时追加同一份核算。仅访问新建的临时库。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shutil import which
from subprocess import run as execute
import os

from private_database import temporary_database
from task_value_cases import Value, run

psql = which("psql") or "/opt/homebrew/opt/libpq/bin/psql"
with temporary_database() as (port, password):
    os.environ.update(TASK_DB_PORT=str(port), TASK_DB_USER="nexus", TASK_DB_PASSWORD=password, TASK_DB_NAME="postgres")

    def sql(statement):
        return execute([psql, "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "nexus", "-h", "127.0.0.1",
                        "-p", str(port), "postgres"], env=dict(os.environ, PGPASSWORD=password),
                       text=True, input=statement, stdout=-1, check=True).stdout.strip()

    sql("create table project(id int primary key,tenant text); insert into project values(1,'alpha');")
    sql(Path("control/src/main/resources/db/migration/V58__task_value.sql").read_text())
    sql(Path("control/src/main/resources/db/migration/V60__task_timeline.sql").read_text())
    case = Value()
    case.setUp()
    try:
        args = case.prepare()
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(lambda _: run(*args, expected=0)["revision"], range(2))) == [1, 1]
        case.spec["finance"] = None
        args = case.prepare()
        case.assertRaises(ValueError, run, *args, expected=0)
        assert run(*args, expected=1)["revision"] == 2
        assert sql("select count(*) from step_event") == "2"
        assert sql("select count(*) from task_timeline") == "2"
        case.events[-1]["occurredAt"] = 16
        case.assertRaises(ValueError, run, *case.prepare(), expected=2)
        assert sql("select count(*) from task_timeline") == "2"
        case.events.pop()
        case.assertRaises(ValueError, run, *case.prepare(), expected=2)
        assert sql("select count(*) from task_timeline") == "2"
        args = case.prepare()
        sql("update project set tenant='other';")
        case.assertRaises(ValueError, run, *args, expected=2)
        assert sql("select report->>'decision' from task_value_snapshot order by revision") == "REVIEW\nHOLD"
    finally:
        case.doCleanups()
print("PASS concurrent replay, stale revision, project reassignment and historical value")
