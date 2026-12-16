"""验证归档清理只操作可证明过期的文件。"""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/recovery"))
from retain import retain


def verify(root):
    wal=root/"wal"
    wal.mkdir()
    bases=[]
    for n in range(1,5):
        base=root/f"base-2026120{n}T000000Z"
        base.mkdir()
        bases.append(base)
        (base/"backup_manifest").touch()
        (base/"backup_label").write_text(f"START WAL LOCATION: 0/0 (file 00000006{n:016X})")
    label=bases[-1]/"backup_label"
    valid=label.read_text()
    label.write_text("invalid")
    try:
        retain(root)
        raise AssertionError("无效标签未中止清理")
    except ValueError:
        pass
    assert all(p.exists() for p in bases)
    label.write_text(valid)
    keep=["00000007.history","000000010000000000000002","000000070000000000000003",
          "000000060000000000000001.partial"]
    old="000000060000000000000001"
    for name in [old,*keep]:
        (wal/name).touch()
    retain(root)
    assert not bases[0].exists() and all(p.exists() for p in bases[1:])
    assert set(p.name for p in wal.iterdir())==set(keep)


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as path:
        verify(Path(path))
    print("PASS retention")
