"""运营消息的本地收件协议。只有匹配同一项目、序号和类型的已提交记录可确认。"""
from enum import Enum
import json


class Result(Enum):
    FIRST = "first"
    DUPLICATE = "duplicate"
    REJECTED = "rejected"
    DEFERRED = "deferred"


def unique_fields(pairs):
    """拒绝重复字段，避免同一消息被不同消费者解释为两条事件。"""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError()
    return obj


async def record(db, subject, data, prefix):
    """首次投递只需一条语句。零行时另取已提交快照，覆盖并发抢先提交的情况。"""
    try:
        obj = json.loads(data, object_pairs_hook=unique_fields)
        project, seq, topic = obj["project"], obj["seq"], obj["topic"]
        if (type(project) is not int or type(seq) is not int or not isinstance(topic, str)
                or subject != f"{prefix}.{project}" or len(obj) != 3
                or not -2**31 <= project < 2**31 or not -2**63 <= seq < 2**63
                or not topic or "\x00" in topic):
            raise ValueError()
        topic.encode()
    except (KeyError, TypeError, ValueError, RecursionError):
        return Result.REJECTED

    if not db.autocommit:
        raise RuntimeError("收件连接必须在返回前提交")
    result = await db.execute("""update nexus_bus.delivery set consumed=clock_timestamp()
        where project=%s and seq=%s and topic=%s and consumed is null""", (project, seq, topic))
    if result.rowcount == 1:
        return Result.FIRST
    if result.rowcount != 0:
        raise RuntimeError("收件影响行数异常")

    check = await db.execute("""select topic=%s,consumed is not null from nexus_bus.delivery
        where project=%s and seq=%s""", (topic, project, seq))
    saved = await check.fetchone()
    if saved is None:
        return Result.DEFERRED
    if not saved[0]:
        return Result.REJECTED
    return Result.DUPLICATE if saved[1] else Result.DEFERRED
