"""R3/R5 离线反例。独立临时数据库只模拟控制协议，不接触生产目录。"""

import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from chunking_v9_physical import timeline

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from v9_operations import (
    Blocked,
    Request,
    Snapshot,
    approve,
    database,
    execute,
    initialize,
    route,
)


def fixture():
    events = timeline()[0]
    return Snapshot(
        tuple(events[:-1]), tuple(events[-1:]), (("user", "d1"), ("old", "d1"), ("user", "d4")), (("old", "d1"),)
    )


def request(root, op="restore", action="RESTORE", instance="copy-a"):
    return Request(
        "run",
        op,
        op,
        action,
        instance,
        route(root),
        fixture().manifest(),
        4_000_000_000_000_000_000,
        "operator",
        "reviewer",
        "requester",
        1,
    )


def verify(instance):
    return fixture().manifest()


class Operations(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "isolation"
        initialize(self.root, fixture())
        self.authority("UPDATE checkpoint SET isolated=1")
        self.q = request(self.root)

    def authority(self, sql):
        with database(self.root / "authority") as db, db:
            db.execute(sql)

    def rows(self, name, query):
        with database(self.root / name) as db:
            return db.execute(query).fetchall()

    def status(self):
        return self.rows("operations", "SELECT status FROM operation")[0][0]

    def run_action(self, q, hook=lambda stage: None):
        return execute(self.root, q, "operator", verify, hook)

    def submit(self, q):
        approve(self.root, q, "reviewer")
        return self.run_action(q)

    def test_approval_and_replay(self):
        for bad in [
            replace(self.q, applicant="reviewer"),
            replace(self.q, operator="reviewer"),
            replace(self.q, partition="private-b"),
            replace(self.q, environment="LIVE"),
        ]:
            with self.assertRaises(Blocked):
                approve(self.root, bad, "reviewer")
        with self.assertRaises(Blocked):
            execute(self.root, self.q, "stale-worker", verify)
        self.assertEqual(self.submit(self.q), "SUCCEEDED")
        for bad in [
            replace(self.q, action="RESUME_READ"),
            replace(self.q, instance="copy-b"),
            replace(self.q, op="other"),
            replace(self.q, key="other"),
        ]:
            with self.assertRaisesRegex(Blocked, "REQUEST_CONFLICT"):
                self.run_action(bad)
        self.assertEqual(self.run_action(self.q), "SUCCEEDED")
        self.assertEqual(route(self.root), ("G0", 107, 15, 9, "SUSPENDED"))

    def test_recheck_and_independent_resume(self):
        self.assertEqual(self.submit(replace(self.q, op="expired", key="expired", expires=0)), "REJECTED")
        approve(self.root, self.q, "reviewer")
        self.authority("UPDATE approval SET revoked=1")
        self.assertEqual(self.run_action(self.q), "REJECTED")
        self.assertEqual(self.submit(request(self.root, "new")), "SUCCEEDED")
        self.assertEqual(self.submit(request(self.root, "wrong", "RESUME_READ", "copy-b")), "REJECTED")
        self.assertEqual(self.submit(request(self.root, "resume", "RESUME_READ")), "SUCCEEDED")
        self.assertEqual(route(self.root), ("G0", 107, 15, 9, "OPEN"))
        self.assertEqual(self.rows("catalog", "SELECT count(*) FROM effects"), [(2,)])

    def test_unavailable_before_commit(self):
        approve(self.root, self.q, "reviewer")
        archive = self.root / "archive"
        archive.rename(self.root / "offline")
        with self.assertRaises(sqlite3.OperationalError):
            self.run_action(self.q)
        self.assertEqual(self.status(), "PENDING")
        self.assertEqual(self.rows("catalog", "SELECT op FROM effects"), [])
        (self.root / "offline").rename(archive)
        self.assertEqual(self.run_action(self.q), "SUCCEEDED")

    def test_outbox_after_effect(self):
        approve(self.root, self.q, "reviewer")

        def lose_archive(stage):
            if stage == "before_archive":
                (self.root / "archive").rename(self.root / "offline")

        with self.assertRaises(sqlite3.OperationalError):
            self.run_action(self.q, lose_archive)
        self.assertEqual(self.status(), "AUDIT_PENDING")
        with self.assertRaisesRegex(Blocked, "UNSETTLED"):
            self.submit(request(self.root, "resume", "RESUME_READ"))
        (self.root / "offline").rename(self.root / "archive")
        self.assertEqual(self.run_action(self.q), "SUCCEEDED")
        self.assertEqual(
            self.rows("archive", "SELECT * FROM event"), self.rows("operations", "SELECT * FROM event")
        )
        for sql in [
            "UPDATE event SET entry='bad'",
            "DELETE FROM event",
            "INSERT OR REPLACE INTO event VALUES('restore',1,'bad')",
        ]:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "LOCKED"):
                self.rows("archive", sql)
        self.assertEqual(self.rows("catalog", "SELECT count(*) FROM effects"), [(1,)])

    def test_crash_recovery(self):
        approve(self.root, self.q, "reviewer")
        process = subprocess.run(
            [sys.executable, "-B", __file__, "--exit", str(self.root)], timeout=15, check=False
        )
        self.assertEqual(process.returncode, 71)
        self.assertEqual(self.status(), "RUNNING")
        self.assertEqual(self.run_action(self.q), "SUCCEEDED")
        self.assertEqual(self.rows("catalog", "SELECT count(*) FROM effects"), [(1,)])

    def test_unknown_receipt(self):
        approve(self.root, self.q, "reviewer")

        def lose_reply(stage):
            if stage == "after_commit":
                raise TimeoutError

        with self.assertRaises(TimeoutError):
            self.run_action(self.q, lose_reply)
        self.assertEqual(self.status(), "UNKNOWN")
        self.authority("UPDATE approval SET revoked=1")
        self.assertEqual(self.run_action(self.q), "SUCCEEDED")
        self.assertEqual(self.rows("catalog", "SELECT count(*) FROM effects"), [(1,)])

    def test_missing_commit_proof_holds_the_gate(self):
        approve(self.root, self.q, "reviewer")

        def lose_reply(stage):
            if stage == "after_commit":
                raise TimeoutError

        with self.assertRaises(TimeoutError):
            self.run_action(self.q, lose_reply)
        with database(self.root / "catalog") as db, db:
            db.execute("DELETE FROM effects")
        with self.assertRaisesRegex(TimeoutError, "UNKNOWN_EFFECT"):
            self.run_action(self.q)
        self.assertEqual(self.status(), "UNKNOWN")
        with self.assertRaisesRegex(Blocked, "UNSETTLED"):
            self.submit(request(self.root, "resume", "RESUME_READ"))

    def test_race(self):
        other = request(self.root, "other", instance="copy-b")
        start = threading.Barrier(2)
        for q in (self.q, other):
            approve(self.root, q, "reviewer")

        def claim(q):
            start.wait(10)
            return self.run_action(q)

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(claim, (self.q, other))), ["REJECTED", "SUCCEEDED"])
        self.assertEqual(self.rows("catalog", "SELECT count(*) FROM effects"), [(1,)])
        self.assertEqual(route(self.root)[2:4], (15, 9))

    def test_authority_drift(self):
        for index, (column, value, saved) in enumerate(
            [
                ("isolated", 0, 1),
                ("pending", 1, 0),
                ("seq", 106, 107),
                ("manifest", "'x'", "'" + self.q.manifest + "'"),
            ]
        ):
            self.authority(f"UPDATE checkpoint SET {column}={value}")
            self.assertEqual(self.submit(request(self.root, str(index))), "REJECTED")
            self.authority(f"UPDATE checkpoint SET {column}={saved}")
        approve(self.root, self.q, "reviewer")
        self.assertEqual(execute(self.root, self.q, "operator", lambda _: None), "REJECTED")
        self.assertEqual(route(self.root), self.q.route)

    def test_drift_during_verification(self):
        approve(self.root, self.q, "reviewer")

        def revoke(instance):
            self.authority("UPDATE policy SET revision=2, active=0")
            return verify(instance)

        self.assertEqual(execute(self.root, self.q, "operator", revoke), "REJECTED")
        self.assertEqual(route(self.root), self.q.route)

    def test_archive_conflict_does_not_change_visibility(self):
        self.assertEqual(self.submit(self.q), "SUCCEEDED")
        with database(self.root / "operations") as db, db:
            db.execute("UPDATE event SET entry='altered' WHERE seq=2")
        with self.assertRaisesRegex(Blocked, "AUDIT_CONFLICT"):
            self.run_action(self.q)
        self.assertEqual(route(self.root)[4], "SUSPENDED")

    def test_tail_and_tombstones(self):
        snap = fixture()
        self.assertEqual(
            snap.replay(),
            {
                "sequence": 107,
                "live": {"d1": 3},
                "deleted": ["d2", "d3", "d4"],
                "allowed": [("user", "d1")],
                "tasks": 8,
            },
        )
        for delta in [
            snap.delta * 2,
            (dict(snap.delta[0], sequence=109),),
            snap.delta + (dict(snap.delta[0], sequence=108, deleted=False),),
        ]:
            with self.assertRaises(Blocked):
                replace(snap, delta=delta).replay()
        for i, stale in enumerate([replace(snap, delta=()), replace(snap, revoked=())]):
            q = replace(request(self.root, str(i)), manifest=stale.manifest())
            self.assertEqual(self.submit(q), "REJECTED")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--exit":
        root = Path(sys.argv[2])
        execute(
            root,
            request(root),
            "operator",
            verify,
            lambda stage: os._exit(71) if stage == "after_commit" else None,
        )
    else:
        unittest.main()
