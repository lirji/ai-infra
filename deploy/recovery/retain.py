"""保留最近三个校验过的基线，按最老基线起点保留所有时间线的 WAL。"""
from pathlib import Path
import re
import shutil

def retain(root):
    """先解析所有保留基线，遇到不完整标签时禁止继续删除。"""
    bases = sorted(p for p in root.glob("base-*") if re.fullmatch(r"base-\d{8}T\d{6}Z",p.name)
                   and (p/"backup_manifest").is_file())
    if len(bases) > 3:
        starts = []
        for base in bases[-3:]:
            first = (base/"backup_label").read_text().splitlines()[0]
            match = re.search(r"file [A-F0-9]{8}([A-F0-9]{16})\)",first)
            if not match:
                raise ValueError("基线缺少 WAL 文件标识")
            starts.append(match.group(1))
        for base in bases[:-3]:
            shutil.rmtree(base)
        for segment in (root/"wal").iterdir():
            if re.fullmatch(r"[A-F0-9]{24}",segment.name) and segment.name[8:] < min(starts):
                segment.unlink()


if __name__ == "__main__":
    retain(Path("/var/lib/postgresql/data"))
