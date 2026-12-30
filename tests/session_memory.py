"""仅在专用短期 PostgreSQL 实例执行应用会话组件验收。"""
import os
import subprocess
from private_database import temporary_database

with temporary_database() as (port,password):
    subprocess.run(["go","test","-count=1","-race","-v","./sessionmemory"],cwd="gateway",
        env=dict(os.environ,SESSION_MEMORY_TEST_PORT=str(port),SESSION_MEMORY_TEST_PASSWORD=password),check=True,timeout=180)
