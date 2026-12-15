"""只在临时 PostgreSQL 与隔离控制面运行策略编辑器浏览器验收。"""
import os,subprocess
from budget import run

def policy_ui(base):
    env={k:os.environ[k] for k in ("HOME","PATH","ADMIN_PASSWORD")}
    subprocess.run(["node","policy-test.mjs"],cwd="nexus-console",env=dict(env,POLICY_BASE=base),timeout=120,check=True)

if __name__=="__main__":run(policy_ui)
