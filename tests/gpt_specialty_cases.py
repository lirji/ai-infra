"""冻结的合成题回执。离线验证正确答案、已知错误和账本异常，CI 无需模型密钥。"""
from pathlib import Path
import unittest
from gpt_replay import Replay

RAW = Path(__file__).with_name("gpt_specialty_fixture.jsonl").read_bytes()
PIN = "fb837c96cae0c2359fc443c8b88eefeb34203a6a6a66aa3bfbbdb30c8392a62b"


class SpecialtyEvidence(unittest.TestCase):
    def test_full(self):
        report = Replay(RAW, PIN).verify()
        self.assertEqual(report["totalNano"], 1978400)
        results = report["results"]
        self.assertEqual(results["D04"]["missing"], "HANDOFF")
        self.assertEqual(results["D06"], dict(CONFIRM=True, CORRECT=True, DELETE=True))
        trial = results["D05"]
        self.assertEqual(trial["decision"], "HOLD")
        self.assertEqual([trial["arms"][a]["falseAccept"] for a in "ABCD"], [1, 0, 0, 0])
        self.assertEqual(trial["wrongSupported"], {"stale": {"C": 1, "D": 1}})
        self.assertEqual(sum(m["n"] for m in results["D07"].values()), 21)
        self.assertEqual(results["D08"], dict(guardStatus=412, pilot=True, injected=502,
                                               fallback=True, published=False))

    def test_digest(self):
        with self.assertRaises(ValueError):
            Replay(RAW + b" ", PIN)

    def test_invalid_evidence(self):
        # 摘要通过后再模拟内部不一致，确保不是只验证文件哈希。
        for problem in ("missing", "intent", "request", "cost", "prompt", "citation", "fault", "daily"):
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                replay = Replay(RAW, PIN)
                rows = replay.rows
                if problem == "missing":
                    del rows[2]
                elif problem == "intent":
                    rows[4]["intent"] = rows[1]["intent"]
                elif problem == "request":
                    rows[5]["request"] = rows[6]["request"] = rows[2]["request"]
                elif problem == "cost":
                    rows[3]["nano"] += 1
                elif problem == "prompt":
                    rows[1]["inputDigest"] = rows[4]["inputDigest"]
                elif problem == "citation":
                    rows[2]["answer"] = rows[2]["answer"].replace("limit", "7")
                elif problem == "fault":
                    next(row for row in rows if row.get("injected") is True)["nano"] = 0
                else:
                    rows[-2]["daily"][0]["unresolved"] = 0
                replay.verify()


if __name__ == "__main__":
    unittest.main()
