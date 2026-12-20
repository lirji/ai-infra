"""本机真库、真 JetStream，独立流验证失败和重复投递。"""
import asyncio
import re
import sys

import bridge as b
import nats
import psycopg


async def trial(name):
    assert re.fullmatch("trial_[a-f0-9]{16}", name)
    stream, prefix = name.upper(), name + ".ops"
    async with await b.database(name) as db, await b.connect() as nc:
        js = nc.jetstream()
        await js.add_stream(b.StreamConfig(name=stream, subjects=[prefix+".*"],
            storage=b.StorageType.FILE, num_replicas=b.REPLICAS, max_age=600, max_bytes=1024*1024, duplicate_window=30))
        try:
            sub = await b.subscribe(js, stream, prefix)
            async with await psycopg.AsyncConnection.connect(
                    host="127.0.0.1", port=19432, user="nexus", dbname=name, autocommit=True) as owner:
                await owner.execute("""begin; insert into event_history values(1,3,'CHANGE'); rollback;
                    insert into event_history values(1,2,'CHANGE'),(2,9,'CHARGE')""")
            try:
                await db.execute("delete from nexus_bus.delivery")
                raise AssertionError("投递账户越权")
            except psycopg.errors.InsufficientPrivilege:
                pass
            dead = await b.connect()
            offline = dead.jetstream()
            await dead.close()
            try:
                await b.publish(db, offline, stream, prefix)
                raise AssertionError("断线时发布成功")
            except nats.errors.ConnectionClosedError:
                pass
            async def stats():
                query = await db.execute("""select count(*),min(attempts),max(attempts),
                    count(consumed),max(consumed) from nexus_bus.delivery""")
                return await query.fetchone()
            assert await stats() == (3,0,1,0,None)
            await b.publish(db, js, stream, prefix)
            assert (await js.stream_info(stream)).state.messages == 2
            await db.execute("update nexus_bus.delivery set retry_after=now() where (project,seq)=(1,2)")
            await b.publish(db, js, stream, prefix)
            # 模拟未收到发布确认，提前释放租约。流内仍只有三条消息。
            await db.execute("update nexus_bus.delivery set retry_after=now()")
            await b.publish(db, js, stream, prefix)
            assert (await js.stream_info(stream)).state.messages == 3
            batch = await sub.fetch(3, timeout=3)
            assert len(batch) == 3
            for msg in batch:
                assert set(b.json.loads(msg.data)) == {"project","seq","topic"}
            for msg in batch[:2]:
                await b.receive(db, msg, prefix)
            await nc.close()
            try:
                await b.receive(db, batch[2], prefix)
                raise AssertionError("断线时确认成功")
            except nats.errors.ConnectionClosedError:
                pass
            before = await stats()
            assert before[:4] == (3,2,3,3)
            async with await b.connect() as retry:
                client = retry.jetstream()
                consumer = await b.subscribe(client, stream, prefix)
                msg, = await consumer.fetch(1, timeout=14)
                assert msg.metadata.num_delivered >= 2
                await b.receive(db, msg, prefix)
                assert await stats() == before and b.STATS["received_total"] == 3
                await client.publish(prefix+".2", b'{"project":1,"seq":9,"topic":"USAGE"}')
                invalid, = await consumer.fetch(1, timeout=2)
                await b.receive(db, invalid, prefix)
                assert b.STATS["rejected_total"] == 1
                await retry.flush()
                assert (await consumer.consumer_info()).num_ack_pending == 0
                # 耗尽预算后留在数据库待人工处理，重复领取不能绕过隔离。
                await db.execute("update nexus_bus.delivery set consumed=null, attempts=%s, retry_after=now() where project=2 and seq=9",(b.MAX_ATTEMPTS,))
                await b.publish(db,client,stream,prefix)
                assert (await stats())[:4] == (3,2,b.MAX_ATTEMPTS,2)
                assert b.STATS["published_total"] == 6
                # 模拟迟到的合法回执，幂等条件更新应终止隔离。
                await client.publish(prefix+".2", b'{"project":2,"seq":9,"topic":"CHARGE"}')
                late, = await consumer.fetch(1, timeout=3)
                await b.receive(db,late,prefix)
                assert (await stats())[3] == 3
                # 独立发布连接阻塞时，消费侧仍可确认之前已进入流的消息。
                await client.publish(prefix+".2", b'{"project":2,"seq":9,"topic":"CHARGE"}')
                async with await b.database(name) as producer:
                    slow = asyncio.create_task(producer.execute("select pg_sleep(2)"))
                    await asyncio.wait_for(b.consume_once(db, consumer, prefix),1.5)
                    assert not slow.done() and (await consumer.consumer_info()).num_ack_pending==0
                    await slow
            print("PASS concurrent consumption during slow producer")
            print("PASS rollback, backfill, grants, retry, dedup, durable redelivery, tenant check")
        finally:
            async with await b.connect() as cleanup:
                await cleanup.jetstream().delete_stream(stream)


asyncio.run(trial(sys.argv[1]))
