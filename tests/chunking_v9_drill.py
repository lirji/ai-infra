"""索引独立负例。这里只检查门禁，未把合成对象登记为一次演练。"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/verify-v9-drill"
GATE = runpy.run_path(str(SCRIPT))


def report(version):
    cases, files = GATE["expected"](version)
    result = dict(scope="isolated-component-drill", production="HOLD", cases=cases,
                  exports={f"v9-{name}.json": hashlib.sha256(b"{}").hexdigest() for name in files})
    if version > 1:
        result["schema"] = f"isolated-component-drill/{version}"
    return result


class DrillGate(unittest.TestCase):
    def test_all_cases_must_be_present_exactly_once(self):
        for version, count in enumerate((13, 18, 21, 22, 23, 24), start=1):
            index = report(version)
            actual, files = GATE["manifest"](index)
            self.assertEqual(actual, version)
            self.assertEqual(len(files), count)
            for group, cases in index["cases"].items():
                for item in cases:
                    changed = deepcopy(index)
                    changed["cases"][group].remove(item)
                    with self.assertRaises(SystemExit):
                        GATE["manifest"](changed)
                repeated = deepcopy(index)
                repeated["cases"][group].append(cases[0])
                with self.assertRaises(SystemExit):
                    GATE["manifest"](repeated)
            missing = deepcopy(index)
            del missing["exports"]["v9-rollback.json"]
            with self.assertRaises(SystemExit):
                GATE["manifest"](missing)

    def test_no_downgrade_extra_fields_or_production_approval(self):
        for version in range(1, GATE["CURRENT"]):
            with self.assertRaises(SystemExit):
                GATE["manifest"](report(version), current=True)
            downgraded = report(version)
            downgraded["cases"] = report(GATE["CURRENT"])["cases"]
            with self.assertRaises(SystemExit):
                GATE["manifest"](downgraded)
        GATE["manifest"](report(GATE["CURRENT"]), current=True)
        for change in (dict(schema=None), dict(production="GO"), dict(scope="production"),
                       dict(schema=f"isolated-component-drill/{GATE['CURRENT'] + 1}"), dict(exports=[]), dict(rawDocId="x")):
            with self.assertRaises(SystemExit):
                GATE["manifest"]({**report(GATE["CURRENT"]), **change})

    def test_json_and_file_rejections(self):
        for bad in (b'{"cases":{},"cases":{}}', b'{"n":NaN}', b'{"outer":{"n":1,"n":1}}', b'{"n":Infinity}'):
            with self.assertRaises(ValueError):
                GATE["parse"](bad)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "oversize"
            path.write_bytes(b"12345")
            with self.assertRaises(SystemExit):
                GATE["read"](path, 4)
            link = Path(root) / "linked"
            link.symlink_to(path)
            with self.assertRaises(SystemExit):
                GATE["read"](link, 5)

    def test_missing_overwritten_or_newer_export_fails_before_individual_checks(self):
        with tempfile.TemporaryDirectory() as root, patch.object(sys, "argv", [str(SCRIPT), "--require-current", root]):
            index = Path(root) / "v9-migration.json"
            index.write_text(json.dumps(report(GATE["CURRENT"])))
            path = Path(root) / "v9-synthetic-selection.json"
            with self.assertRaisesRegex(SystemExit, "缺少本轮"):
                GATE["main"]()
            path.write_bytes(b"{}")
            os.utime(index, (10, 10))
            with self.assertRaisesRegex(SystemExit, "晚于"):
                GATE["main"]()
            path.write_bytes(b'{"extra":1}')
            os.utime(path, (1, 1))
            with self.assertRaisesRegex(SystemExit, "摘要不一致"):
                GATE["main"]()


if __name__ == "__main__":
    unittest.main()
