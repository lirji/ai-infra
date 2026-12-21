"""将已入库的运营事件可靠投递至本机 JetStream，只传递标识。"""
import asyncio
from collections import deque
from contextlib import AsyncExitStack
import json
import random
import os
import time
from pathlib import Path

import nats
import psycopg
from bus_receipts import Result, record
from nats.js.api import AckPolicy, ConsumerConfig, StorageType, StreamConfig
from nats.js.errors import NotFoundError

SECRETS = Path("/run/secrets")
CLUSTER = os.getenv("NEXUS_BUS_CLUSTER") == "1"
REPLICAS = 3 if CLUSTER else 1
SERVERS = [f"nats://127.0.0.1:{p}" for p in (range(19243,19246) if CLUSTER else [19242])]
STATS = dict(cluster_enabled=int(CLUSTER), current_replicas=0, errors_total=0, published_total=0, received_total=0, rejected_total=0,
             duplicates_total=0, deferred_total=0, pending=0, oldest_seconds=0, dead_letters=0, inflight=0, high_water=0, clock_skew_total=0, redelivered_total=0)
last_ok = {"producer": 0, "consumer": 0, "metrics": 0}
MAX_ATTEMPTS = 8
CONSUMERS = 4
MAX_PENDING = 64
MAX_BATCH = 64
BUCKETS = (.005, .01, .025, .05, .1, .25, .5, 1, 2, 5, 10, 30, 60, 120)


class Histogram:
    """固定桶与固定阶段名。事件、项目、主题和异常文本均不进入指标。"""

    def __init__(self):
        self.count = 0
        self.total = 0.
        self.buckets = [0] * len(BUCKETS)

    def observe(self, seconds):
        if seconds < 0:
            STATS["clock_skew_total"] += 1
            return
        self.total += seconds
        self.count += 1
        for i, upper in enumerate(BUCKETS):
            if seconds <= upper:
                self.buckets[i] += 1

    def lines(self, stage):
        key = "nexus_bus_stage_seconds"
        for upper, count in zip(BUCKETS, self.buckets):
            yield f'{key}_bucket{{stage="{stage}",le="{upper}"}} {count}\n'
        yield f'{key}_bucket{{stage="{stage}",le="+Inf"}} {self.count}\n'
        yield f'{key}_sum{{stage="{stage}"}} {self.total}\n'
        yield f'{key}_count{{stage="{stage}"}} {self.count}\n'


STAGES = {name: Histogram() for name in ("queue", "publish", "delivery", "commit", "ack")}


def pace(count, limit, idle):
    """有积压时继续逐条领取，满轮放大上限。空轮按 50 毫秒至 1 秒退避。"""
    if count:
        return (min(MAX_BATCH, 2 * limit) if count == limit else 8), 0
    return 8, min(1., max(.05, idle*2))


def jitter(seconds):
    return random.uniform(.75*seconds, seconds)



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


async def publish(db, js, stream, prefix, limit=32):
    """未收到消费回执的行在租约过期后重发，后提交的小序号也能领取。"""
    # 逐条领取，避免首条断线时后面尚未发送的记录也耗尽重试预算。
    sent = 0
    for _ in range(min(limit, MAX_BATCH)):
        rows = await db.execute("""
            with picked as (
              select project,seq from nexus_bus.delivery
              where consumed is null and retry_after<=now() and attempts<%s
              order by retry_after,seq limit 1 for update skip locked)
            update nexus_bus.delivery d set attempts=attempts+1,
              retry_after=now()+least(120,10*(1<<least(attempts,4)))*interval '1 second'
            from picked p where (d.project,d.seq)=(p.project,p.seq)
            returning d.project,d.seq,d.topic,extract(epoch from clock_timestamp()-d.queued)""", (MAX_ATTEMPTS,))
        row = await rows.fetchone()
        if not row:
            break
        project, seq, topic, queued = row
        data = json.dumps(dict(project=project, seq=seq, topic=topic)).encode()
        start = time.monotonic()
        await js.publish(f"{prefix}.{project}", data, stream=stream,
                         headers={"Nats-Msg-Id": f"{stream}:{project}:{seq}"})
        STAGES["queue"].observe(float(queued))
        STAGES["publish"].observe(time.monotonic()-start)
        STATS["published_total"] += 1
        sent += 1
    return sent


async def receive(db, msg, prefix):
    """先提交条件更新再确认消息。回执丢失后的重投不会覆盖首次收件时间。"""
    started = time.monotonic()
    # 每条数据库语句最多四秒。额外复核也计入同一总时限，异常时不发送任何终态确认。
    async with asyncio.timeout(6):
        outcome = await record(db, msg.subject, msg.data, prefix)
    if outcome is Result.REJECTED:
        STATS["rejected_total"] += 1
        await msg.term()
        return
    if outcome is Result.DEFERRED:
        # 恢复阶段可能先看到消息，随后才看到投递记录。逐步退避，保留持久订阅的重投机会。
        STATS["deferred_total"] += 1
        exponent = min(6, max(0, msg.metadata.num_delivered-1))
        await msg.nak(delay=jitter(min(60, 2**exponent)))
        return
    if outcome is Result.FIRST:
        STATS["received_total"] += 1
        STAGES["commit"].observe(time.monotonic()-started)
        STAGES["delivery"].observe(time.time()-msg.metadata.timestamp.timestamp())
    elif outcome is Result.DUPLICATE:
        STATS["duplicates_total"] += 1
    else:
        raise RuntimeError("未识别的运营事件收件结果")
    started = time.monotonic()
    await msg.ack_sync(timeout=2)
    STAGES["ack"].observe(time.monotonic()-started)


class Deliveries:
    """同一项目只启动一个排队任务。跨批次共享上限，不等待整批最慢的项目。"""

    def __init__(self, connections, group, prefix):
        self.pool = asyncio.Queue()
        for db in connections:
            self.pool.put_nowait(db)
        self.group = group
        self.prefix = prefix
        self.subjects = {}
        self.pending = 0
        self.high_water = self.accepted = 0
        self.space = asyncio.Event()
        self.space.set()

    async def fetch(self, sub):
        await self.space.wait()
        try:
            messages = await sub.fetch(min(32, MAX_PENDING-self.pending), timeout=1)
        except nats.errors.TimeoutError:
            return 0
        for msg in messages:
            # 只有单一拉取入口，按 JetStream 交付顺序追加。主题与项目号仍在入库前逐条核对。
            if msg.metadata.num_delivered > 1:
                STATS["redelivered_total"] += 1
            subject = msg.subject
            if subject not in self.subjects:
                self.subjects[subject] = deque()
                self.group.create_task(self.drain(subject))
            self.subjects[subject].append(msg)
        self.accepted += len(messages)
        self.pending += len(messages)
        self.high_water = max(self.high_water, self.pending)
        STATS["high_water"] = max(STATS["high_water"], self.pending)
        STATS["inflight"] = self.pending
        if self.pending >= MAX_PENDING:
            self.space.clear()
        return len(messages)

    async def renew(self):
        """等待同项目前序提交时仅延长交付时限。未发送终态确认，进程结束后仍会重投。"""
        messages = [msg for queue in self.subjects.values() for msg in queue]
        for msg in messages:
            if not msg.is_acked:
                await msg.in_progress()

    async def maintain(self):
        while True:
            await asyncio.sleep(3)
            await self.renew()

    async def drain(self, subject):
        """每次使用一条独立连接。失败由任务组取消整个未确认窗口，等待持久订阅重投。"""
        queue = self.subjects[subject]
        while queue:
            db = await self.pool.get()
            try:
                await receive(db, queue[0], self.prefix)
            finally:
                self.pool.put_nowait(db)
            queue.popleft()
            self.pending -= 1
            STATS["inflight"] = self.pending
            self.space.set()
        del self.subjects[subject]


async def consume(db, js, nc, ready):
    async with AsyncExitStack() as stack:
        connections = [db]
        for _ in range(CONSUMERS-1):
            connections.append(await stack.enter_async_context(await database()))
        sub = await subscribe(js, "NEXUS_OPS", "nexus.ops")
        ready.set()
        async with asyncio.TaskGroup() as group:
            window = Deliveries(connections, group, "nexus.ops")
            renewal = group.create_task(window.maintain())
            while nc.is_connected:
                await window.fetch(sub)
                await nc.flush(timeout=2)
                last_ok["consumer"] = time.monotonic()
            renewal.cancel()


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
                    await consume(db, js, nc, ready)
                limit, idle = 8, 0
                while role != "consumer" and nc.is_connected:
                    if role == "producer":
                        count = await publish(db, js, "NEXUS_OPS", "nexus.ops", limit)
                        limit, idle = pace(count, limit, idle)
                    else:
                        await metrics(db, js)
                        idle = 1
                    await nc.flush(timeout=2)
                    last_ok[role] = time.monotonic()
                    await asyncio.sleep(jitter(idle) if role == "producer" else idle)
        except Exception as error:
            await report(error)
        if last_ok[role]:
            delay = 1
        last_ok[role] = 0
        if role == "metrics":
            STATS["current_replicas"] = 0
        if role == "consumer":
            STATS["inflight"] = 0
        await asyncio.sleep(jitter(delay))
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
            body += "# TYPE nexus_bus_stage_seconds histogram\n"
            body += "".join(line for stage, timer in STAGES.items() for line in timer.lines(stage))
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
