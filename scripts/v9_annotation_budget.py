"""合成演练用本机单账本。无网络调用，禁止将 SQLite 用作跨实例正式计费权威。"""

import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from v9_evaluation import digest, fields, integer, require, token


def price(policy):
    """按供应方报价单位（每百万 Token 的微币）向上取整。"""
    fields(
        policy,
        "run provider model prompt parameters priceRevision currency limitMicros inputPrice outputPrice maxInput maxOutput maxRequests stopOwner",
    )
    for key in ("run", "provider", "model", "priceRevision", "stopOwner"):
        token(policy[key])
    for key in ("prompt", "parameters"):
        require(re.fullmatch("[0-9a-f]{64}", policy[key]))
    require(re.fullmatch("[A-Z]{3}", policy["currency"]))
    for key in (
        "limitMicros",
        "inputPrice",
        "outputPrice",
        "maxInput",
        "maxOutput",
        "maxRequests",
    ):
        integer(policy[key], 1)
    # 分别向上取整，避免合计取整低估单次账单。
    return integer(
        sum(
            (policy["max" + side] * policy[side.lower() + "Price"] + 999999) // 1000000
            for side in ("Input", "Output")
        ),
        1,
    )


class Reservations:
    """同一授权运行固定一路径，预留成功者才可提交。超时保留预留，禁止未经查证的重试。"""

    def __init__(self, path, policy):
        self.policy = dict(policy)
        self.maximum = price(policy)
        self.path = Path(path)
        require(not self.path.is_symlink())
        with self.transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS budget(id INTEGER PRIMARY KEY CHECK(id=1), policy TEXT NOT NULL, stopped INTEGER NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO budget VALUES(1,?,0)", (digest(policy),))
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls(attempt TEXT PRIMARY KEY, target TEXT NOT NULL, reserved INTEGER NOT NULL, receipt TEXT UNIQUE, charge INTEGER)"
            )

    @contextmanager
    def transaction(self):
        # 串行化预算检查与预留。模型调用永远在本机事务之外。
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def reserve(
        self,
        attempt,
        target,
        *,
        current_policy,
        allowed,
        access_revision,
        expected_revision,
    ):
        """target 固定题目、侧别和发送内容。授权或模型漂移后停止后续申请。"""
        token(attempt)
        require(re.fullmatch("[0-9a-f]{64}", target))
        with self.transaction() as db:
            pin, stopped = db.execute(
                "SELECT policy,stopped FROM budget WHERE id=1"
            ).fetchone()
            require(pin == digest(self.policy))
            if stopped:
                return False
            if (
                allowed is not True
                or digest(current_policy) != pin
                or not expected_revision
                or expected_revision != access_revision
            ):
                db.execute("UPDATE budget SET stopped=1")
                return False
            count, spent = db.execute(
                "SELECT count(*),coalesce(sum(coalesce(charge,reserved)),0) FROM calls"
            ).fetchone()
            if (
                count >= self.policy["maxRequests"]
                or spent + self.maximum > self.policy["limitMicros"]
            ):
                return False
            if db.execute(
                "SELECT 1 FROM calls WHERE attempt=? OR (target=? AND charge IS NULL)",
                (attempt, target),
            ).fetchone():
                return False
            db.execute(
                "INSERT INTO calls VALUES(?,?,?,NULL,NULL)",
                (attempt, target, self.maximum),
            )
            return True

    def settle(self, attempt, receipt, charge):
        """核对原供应方请求号。同号改体、重复计费、超预留均锁定后续调用。"""
        token(attempt)
        token(receipt)
        integer(charge)
        with self.transaction() as db:
            require(
                db.execute("SELECT policy FROM budget WHERE id=1").fetchone()[0]
                == digest(self.policy)
            )
            row = db.execute(
                "SELECT receipt, charge FROM calls WHERE attempt=?", (attempt,)
            ).fetchone()
            if row == (receipt, charge):
                return
            if (
                row != (None, None)
                or db.execute(
                    "SELECT 1 FROM calls WHERE receipt=?", (receipt,)
                ).fetchone()
            ):
                db.execute("UPDATE budget SET stopped=1")
            else:
                db.execute(
                    "UPDATE calls SET receipt=?,charge=? WHERE attempt=?",
                    (receipt, charge, attempt),
                )
                if charge <= self.maximum:
                    return
                db.execute("UPDATE budget SET stopped=1")
        raise ValueError("账单需复核，已停止申请")
