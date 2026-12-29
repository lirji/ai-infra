"""在无依赖临时目录中证明拒绝发生在工作区初始化前。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    (root / "scripts").mkdir()
    launcher = root / "scripts/nexus"
    shutil.copy("scripts/nexus", launcher)
    (root / "scripts/env.sh").write_text("touch initialized; exit 88\n")

    def run(command, flag, expected):
        env = {"PATH": os.environ["PATH"], "NEXUS_TEST_STACK": flag}
        result = subprocess.run([launcher, command], capture_output=True, text=True, env=env)
        assert result.returncode == expected, (command, flag, result)
        assert not (root / "initialized").exists()
        if command == "mode":
            data = json.loads(result.stdout)
            assert data["wouldStart"] is (expected == 0)
            return data["mode"]

    assert run("mode", "1", 0) == "TEST"
    assert run("mode", "0", 0) == "LIVE_REQUESTED"
    assert run("mode", "xyz", 2) == "INVALID_MODE"
    run("openai", "1", 2)
    assert not (root / ".local").exists()
    (root / ".local").mkdir()
    (root / ".local/openai-profile").touch()
    for action in ("up", "restart", "openai"):
        run(action, "1", 2)
        run(action, "bad", 2)
    assert run("mode", "1", 2) == "MODE_CONFLICT"
print("PASS startup conflict before environment initialization")
