"""将已入库的运营事件可靠投递至本机 JetStream，只传递标识。"""
import asyncio
import json
import os
import time
from pathlib import Path

import nats
import psycopg
from nats.js.api import AckPolicy, ConsumerConfig, StorageType, StreamConfig
from nats.js.errors import NotFoundError

SECRETS = Path("/run/secrets")
CLUSTER = os.getenv("NEXUS_BUS_CLUSTER") == "1"
REPLICAS = 3 if CLUSTER else 1
SERVERS = [f"nats://127.0.0.1:{p}" for p in (range(19243,19246) if CLUSTER else [19242])]
STATS = dict(cluster_enabled=int(CLUSTER), current_replicas=0, errors_total=0, published_total=0, received_total=0, rejected_total=0,
             pending=0, oldest_seconds=0, dead_letters=0)
last_ok = {"producer": 0, "consumer": 0, "metrics": 0}
MAX_ATTEMPTS = 8


async def database(name="nexus"):
    """独立账户只能领取和确认，自动提交保证网络操作期间不持有行锁。"""
    return await psycopg.AsyncConnection.connect(
        host="127.0.0.1", port=19432, dbname=name, user="nexus_bridge",
        password=(SECRETS/"bus-db").read_text().strip(), autocommit=True,
        connect_timeout=4, options="-c statement_timeout=4000")


async def report(error):
    STATS["errors_total"] += 1
    print("事件通道异常", type(error).__name__)


async def connect():
    return await nats.connect(SERVERS, connect_timeout=2,
                              token=(SECRETS/"bus-token").read_text().strip(),
                              allow_reconnect=False, max_reconnect_attempts=1, error_cb=report)


async def subscribe(js, stream, prefix):
    """重启后复用流和持久消费位置，禁止自动覆盖已有流。"""
    subjects = [prefix + ".*"]
    try:
        info = await js.stream_info(stream)
    except NotFoundError:
        info = await js.add_stream(StreamConfig(
            name=stream, subjects=subjects, num_replicas=REPLICAS, storage=StorageType.FILE,
            max_age=604800, max_bytes=128*1024*1024, duplicate_window=30))
    if (info.config.subjects != subjects or info.config.storage != StorageType.FILE
            or info.config.num_replicas != REPLICAS):
        raise ValueError("流配置不匹配")
    return await js.pull_subscribe(subjects[0], stream=stream, durable="receipts",
        config=ConsumerConfig(durable_name="receipts", ack_policy=AckPolicy.EXPLICIT, ack_wait=10))


async def publish(db, js, stream, prefix):
    """未收到消费回执的行在租约过期后重发，后提交的小序号也能领取。"""
    # 逐条领取，避免首条断线时后面尚未发送的记录也耗尽重试预算。
    for _ in range(32):
        rows = await db.execute("""
            with picked as (
              select project,seq from nexus_bus.delivery
              where consumed is null and retry_after<=now() and attempts<%s
              order by retry_after,seq limit 1 for update skip locked)
            update nexus_bus.delivery d set attempts=attempts+1,
              retry_after=now()+least(120,10*(1<<least(attempts,4)))*interval '1 second'
            from picked p where (d.project,d.seq)=(p.project,p.seq)
            returning d.project,d.seq,d.topic""", (MAX_ATTEMPTS,))
        row = await rows.fetchone()
        if not row:
            break
        project, seq, topic = row
        data = json.dumps(dict(project=project, seq=seq, topic=topic)).encode()
        await js.publish(f"{prefix}.{project}", data, stream=stream,
                         headers={"Nats-Msg-Id": f"{stream}:{project}:{seq}"})
        STATS["published_total"] += 1


async def receive(db, msg, prefix):
    """先提交条件更新再确认消息。回执丢失后的重投不会覆盖首次收件时间。"""
    try:
        obj = json.loads(msg.data)
        project, seq, topic = obj["project"], obj["seq"], obj["topic"]
        if (type(project) is not int or type(seq) is not int or not isinstance(topic, str)
                or msg.subject != f"{prefix}.{project}" or len(obj) != 3
                or not -2**31 <= project < 2**31 or not -2**63 <= seq < 2**63
                or "\x00" in topic):
            raise ValueError()
        topic.encode()
    except (KeyError, TypeError, ValueError, RecursionError):
        STATS["rejected_total"] += 1
        await msg.term()
        return
    result = await db.execute("""update nexus_bus.delivery set consumed=clock_timestamp()
        where project=%s and seq=%s and topic=%s and consumed is null""", (project, seq, topic))
    STATS["received_total"] += result.rowcount
    await msg.ack_sync(timeout=2)


async def consume_once(db, sub, prefix):
    """服务端超时表示本轮无消息，消费连接继续复用。"""
    try:
        messages = await sub.fetch(32, timeout=1)
    except nats.errors.TimeoutError:
        return
    for msg in messages:
        await receive(db, msg, prefix)


async def metrics(db, js):
    row = await db.execute("""select count(*),coalesce(extract(epoch from
        now()-min(queued)),0),count(*) filter(where attempts>=%s and retry_after<=now())
        from nexus_bus.delivery where consumed is null""", (MAX_ATTEMPTS,))
    STATS["pending"], STATS["oldest_seconds"], STATS["dead_letters"] = await row.fetchone()
    group = (await js.stream_info("NEXUS_OPS")).cluster
    STATS["current_replicas"] = (int(bool(group.leader)) + sum(
        peer.current and not peer.offline for peer in group.replicas or []
    )) if group else 1


async def worker(role, ready):
    """各角色独立连接与退避。只有消费者创建和校验流，发布者等待首次就绪。"""
    delay = 1
    if role != "consumer":
        await ready.wait()
    while True:
        try:
            async with await database() as db, await connect() as nc:
                js = nc.jetstream(timeout=3)
                if role == "consumer":
                    sub = await subscribe(js, "NEXUS_OPS", "nexus.ops")
                    ready.set()
                while nc.is_connected:
                    if role == "producer":
                        await publish(db, js, "NEXUS_OPS", "nexus.ops")
                    elif role == "consumer":
                        await consume_once(db, sub, "nexus.ops")
                    else:
                        await metrics(db, js)
                    await nc.flush(timeout=2)
                    last_ok[role] = time.monotonic()
                    delay = 1
                    if role != "consumer":
                        await asyncio.sleep(1)
        except Exception as error:
            await report(error)
        last_ok[role] = 0
        if role == "metrics":
            STATS["current_replicas"] = 0
        await asyncio.sleep(delay)
        delay = min(delay*2, 10)


async def health(reader, writer):
    """只在共享网络命名空间内暴露状态，连接失效时仍可查询错误计数。"""
    try:
        request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
        ok = int(all(t > 0 and time.monotonic()-t < 15 for t in last_ok.values()))
        code, body = "404 Not Found", ""
        if request.startswith(b"GET /ready "):
            code = "200 OK" if ok else "503 Unavailable"
        elif request.startswith(b"GET /metrics "):
            code = "200 OK"
            body = "".join(f"nexus_bus_{k} {v}\n" for k,v in dict(STATS,connected=ok).items())
        writer.write(f"HTTP/1.1 {code}\r\nContent-Type: text/plain; version=0.0.4\r\nConnection: close\r\n\r\n{body}".encode())
        await writer.drain()
    finally:
        writer.close()


async def main():
    async with await asyncio.start_server(health, "127.0.0.1", 19283):
        ready = asyncio.Event()
        async with asyncio.TaskGroup() as workers:
            for role in last_ok:
                workers.create_task(worker(role, ready))


if __name__ == "__main__":
    asyncio.run(main())
