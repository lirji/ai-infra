"""R3/R5 单分区合成演练。仅使用调用方的新临时目录，永不接受生产连接。
SQLite 模拟独立审批、操作账、目录和外部审计。触发器仅验证写入协议，不证明 WORM。
"""

import fcntl
import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path


class Blocked(ValueError):
    """前置条件不成立时保持隔离。"""


def require(ok, code):
    if not ok:
        raise Blocked(code)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


@dataclass(frozen=True)
class Snapshot:
    """从共同备份点和独立追加的提交台账恢复，增量不能由旧快照推断。"""

    base: tuple
    delta: tuple
    grants: tuple
    revoked: tuple

    def manifest(self):
        return digest(asdict(self))

    def replay(self):
        require(0 < len(self.base) <= 1000 and len(self.base) + len(self.delta) <= 1000, "LIMIT")
        live, deleted, writes = {}, set(), 0
        for seq, row in enumerate(self.base + self.delta, 97):
            require(
                set(row) == {"id", "version", "deleted", "sequence"}
                and type(row["deleted"]) is bool
                and type(row["sequence"]) is int
                and type(row["version"]) is int
                and row["sequence"] == seq,
                "LOG_GAP",
            )
            doc = row["id"]
            require(isinstance(doc, str) and doc and doc not in deleted, "RESURRECTION")
            if row["deleted"]:
                require(live.pop(doc, None) == row["version"], "INVALID_DELETE")
                deleted.add(doc)
            else:
                require(live.get(doc, 0) + 1 == row["version"], "INVALID_VERSION")
                live[doc] = row["version"]
                writes += 1
        require(set(self.revoked) <= set(self.grants), "UNKNOWN_GRANT")
        allowed = sorted((actor, doc) for actor, doc in set(self.grants) - set(self.revoked) if doc in live)
        return {"sequence": seq, "live": live, "deleted": sorted(deleted), "tasks": writes, "allowed": allowed}


@dataclass(frozen=True)
class Request:
    """指纹包含完整条件和审核主体，引用只在本次演练内有意义。"""

    run: str
    op: str
    key: str
    action: str
    instance: str
    route: tuple
    manifest: str
    expires: int
    operator: str
    reviewer: str
    applicant: str
    revision: int
    environment: str = "SYNTHETIC"
    partition: str = "private-a"

    @property
    def fingerprint(self):
        return digest(asdict(self))


@contextmanager
def database(path, create=False):
    """打开已有文件时禁止意外新建。进程被终止后由 SQLite 回滚未提交事务。"""
    db = sqlite3.connect(path.resolve().as_uri() + ("?mode=rwc" if create else "?mode=rw"), uri=True)
    try:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA recursive_triggers=ON")
        yield db
    finally:
        db.close()


def initialize(directory, snapshot):
    """仅在新目录创建一次。隔离前置条件由可信测试驱动提供。"""
    state = snapshot.replay()
    root = Path(directory)
    root.mkdir(mode=0o700)
    with database(root / "authority", True) as db, db:
        db.executescript("""
        CREATE TABLE policy(revision INTEGER, active INTEGER);
        INSERT INTO policy VALUES (1,1);
        CREATE TABLE approval(op TEXT PRIMARY KEY, fingerprint TEXT UNIQUE, revoked INTEGER);
        CREATE TABLE checkpoint(manifest TEXT, seq INTEGER, max_epoch INTEGER, max_fence INTEGER,
                                isolated INTEGER, pending INTEGER, owner TEXT, operation TEXT);
        """)
        db.execute(
            "INSERT INTO checkpoint VALUES(?,?,14,8,0,0,NULL,NULL)", (snapshot.manifest(), state["sequence"])
        )
    with database(root / "catalog", True) as db, db:
        db.executescript("""
        CREATE TABLE route(generation TEXT, seq INTEGER, epoch INTEGER, fence INTEGER, gate TEXT);
        CREATE TABLE effects(op TEXT PRIMARY KEY, fingerprint TEXT, receipt TEXT);
        """)
        db.execute("INSERT INTO route VALUES('G0',?,14,8,'SUSPENDED')", (state["sequence"],))
    with database(root / "operations", True) as db, db:
        db.executescript("""
        CREATE TABLE operation(op TEXT PRIMARY KEY, request_key TEXT UNIQUE, fingerprint TEXT,
                               status TEXT, outcome TEXT);
        CREATE TABLE event(op TEXT, seq INTEGER, entry TEXT, PRIMARY KEY(op,seq));
        """)
    with database(root / "archive", True) as db, db:
        db.executescript("""
        CREATE TABLE event(op TEXT, seq INTEGER, entry TEXT, PRIMARY KEY(op,seq));
        CREATE TRIGGER forbid_update BEFORE UPDATE ON event BEGIN SELECT RAISE(ABORT,'LOCKED'); END;
        CREATE TRIGGER forbid_delete BEFORE DELETE ON event BEGIN SELECT RAISE(ABORT,'LOCKED'); END;
        """)


def route(root):
    with database(root / "catalog") as db:
        return db.execute("SELECT * FROM route").fetchone()


def approve(root, request, principal):
    """模拟独立审批服务，principal 来自测试身份夹具。每次执行还要复核当前授权。"""
    require(
        principal == request.reviewer == "reviewer"
        and request.operator == "operator"
        and request.applicant != principal,
        "SELF_APPROVAL",
    )
    require(
        request.action in ("RESTORE", "RESUME_READ")
        and request.environment == "SYNTHETIC"
        and request.partition == "private-a"
        and all(
            type(item) is str and item.strip()
            for item in (request.run, request.op, request.key, request.applicant, request.instance)
        ),
        "SCOPE",
    )
    with database(root / "authority") as db, db:
        db.execute("INSERT INTO approval VALUES(?,?,0)", (request.op, request.fingerprint))


def _event(db, q, state, receipt=None):
    serial = db.execute("SELECT count(*)+1 FROM event WHERE op=?", (q.op,)).fetchone()[0]
    data = encode(
        {
            "op": q.op,
            "seq": serial,
            "state": state,
            "request": q.fingerprint,
            "reviewer": q.reviewer,
            "operator": q.operator,
            "before": q.route,
            "outcome": receipt,
            "at": time.time_ns(),
        }
    )
    db.execute("INSERT INTO event VALUES(?,?,?)", (q.op, serial, data))


def _archive(root, db, op):
    # 外部回执独立提交。进程退出后的同号重送必须比较原内容。
    expected = db.execute("SELECT seq,entry FROM event WHERE op=? ORDER BY seq", (op,)).fetchall()
    require([s for s, _ in expected] == list(range(1, len(expected) + 1)), "AUDIT_GAP")
    with database(root / "archive") as sink, sink:
        sink.executemany(
            "INSERT INTO event VALUES(?,?,?) ON CONFLICT DO NOTHING", [(op, s, data) for s, data in expected]
        )
        observed = sink.execute("SELECT seq,entry FROM event WHERE op=? ORDER BY seq", (op,)).fetchall()
        require(expected == observed, "AUDIT_CONFLICT")


def _apply(root, q, observed, recovering):
    # 合成授权和目录使用两个临时数据库文件。ATTACH 短事务模拟独占领取和目录条件提交。
    with database(root / "catalog") as db, db:
        db.execute("ATTACH DATABASE ? AS auth", ((root / "authority").resolve().as_uri() + "?mode=rw",))
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT fingerprint,receipt FROM effects WHERE op=?", (q.op,)).fetchone()
        if prior:
            require(q.fingerprint == prior[0], "RECEIPT_CONFLICT")
            return json.loads(prior[1])
        current = db.execute("SELECT * FROM route").fetchone()
        if recovering and current != q.route:
            # 指针相同或已改变都不能代替提交回执，不能把未知结果记为失败而放开下一步。
            raise TimeoutError("UNKNOWN_EFFECT")
        require(current == q.route, "STALE_ROUTE")
        require(
            db.execute("SELECT fingerprint,revoked FROM auth.approval WHERE op=?", (q.op,)).fetchone()
            == (q.fingerprint, 0),
            "APPROVAL",
        )
        require(db.execute("SELECT * FROM auth.policy").fetchone() == (q.revision, 1), "POLICY")
        checkpoint, seq, epoch, fence, isolated, pending, owner, _ = db.execute(
            "SELECT * FROM auth.checkpoint"
        ).fetchone()
        require(isolated == 1 and pending == 0, "SOURCE_ACTIVE_OR_PENDING")
        require(q.manifest == checkpoint and q.route[1] == seq and q.route[-1] == "SUSPENDED", "CHECKPOINT")
        require(observed == checkpoint, "TARGET_MISMATCH")
        require(type(q.expires) is int and time.time_ns() < q.expires, "EXPIRED")
        if q.action == "RESTORE":
            require(owner is None and epoch >= q.route[2] and fence >= q.route[3], "ALREADY_CLAIMED")
            epoch += 1
            fence += 1
            db.execute(
                "UPDATE auth.checkpoint SET max_epoch=?,max_fence=?,owner=?,operation=?",
                (epoch, fence, q.instance, q.op),
            )
            gate = "SUSPENDED"
        else:
            require(
                q.action == "RESUME_READ" and owner == q.instance and q.route[2:4] == (epoch, fence), "NOT_OWNER"
            )
            gate = "OPEN"
        db.execute("UPDATE route SET epoch=?, fence=?, gate=?", (epoch, fence, gate))
        receipt = [q.route[0], seq, epoch, fence, gate]
        db.execute("INSERT INTO effects VALUES(?,?,?)", (q.op, q.fingerprint, encode(receipt)))
        return receipt


def execute(root, q, principal, verify, hook=lambda stage: None):
    """同键恢复，审计未送达时阻止后续动作。hook 仅在隔离测试注入断连。"""
    # 临时目录模拟单分区。文件锁只串行化本地演练驱动，进程退出时由内核释放。
    require(principal == q.operator == "operator", "OPERATOR")
    with (root / "gate.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _advance(root, q, verify, hook)


def _advance(root, q, verify, hook):
    with database(root / "operations") as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT op,fingerprint,status FROM operation WHERE request_key=? OR op=?", (q.key, q.op)
            ).fetchall()
            if old:
                require(len(old) == 1 and old[0][:2] == (q.op, q.fingerprint), "REQUEST_CONFLICT")
                if old[0][2] in ("SUCCEEDED", "REJECTED"):
                    _archive(root, db, q.op)
                    return old[0][2]
            else:
                require(
                    not db.execute(
                        "SELECT 1 FROM operation WHERE status NOT IN ('SUCCEEDED','REJECTED')"
                    ).fetchone(),
                    "UNSETTLED",
                )
                db.execute("INSERT INTO operation VALUES(?,?,?,'PENDING',NULL)", (q.op, q.key, q.fingerprint))
                _event(db, q, "PENDING")
        with db:
            db.execute("BEGIN IMMEDIATE")
            _archive(root, db, q.op)
            db.execute(
                "UPDATE operation SET status='RUNNING' WHERE op=? AND status IN ('PENDING','UNKNOWN')", (q.op,)
            )
        # 进程退出可能早于回执写入。同一目录操作号只产生一份回执。
        if db.execute("SELECT status FROM operation WHERE op=?", (q.op,)).fetchone()[0] == "RUNNING":
            hook("before_commit")
            try:
                # 外部实物复核不得占用目录事务。已提交时只核验原回执，不重做操作。
                with database(root / "catalog") as catalog:
                    prior = catalog.execute("SELECT 1 FROM effects WHERE op=?", (q.op,)).fetchone()
                observed = None if prior else verify(q.instance)
                receipt = _apply(root, q, observed, bool(old and old[0][2] in ("UNKNOWN", "RUNNING")))
                hook("after_commit")
                result = "SUCCEEDED"
            except Blocked as failure:
                result, receipt = "REJECTED", str(failure)
            except (TimeoutError, sqlite3.OperationalError):
                with db:
                    db.execute("UPDATE operation SET status='UNKNOWN' WHERE op=? AND status='RUNNING'", (q.op,))
                raise
            with db:
                changed = db.execute(
                    "UPDATE operation SET status='AUDIT_PENDING', outcome=? "
                    "WHERE op=? AND status IN ('RUNNING','UNKNOWN')",
                    (result, q.op),
                )
                if changed.rowcount:
                    _event(db, q, result, receipt)
            hook("before_archive")
        with db:
            db.execute("BEGIN IMMEDIATE")
            _archive(root, db, q.op)
            db.execute("UPDATE operation SET status=outcome WHERE op=? AND status='AUDIT_PENDING'", (q.op,))
            return db.execute("SELECT status FROM operation WHERE op=?", (q.op,)).fetchone()[0]
