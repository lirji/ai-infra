"""本机真库、真 JetStream，独立流验证失败和重复投递。"""
import asyncio
import re
from contextlib import AsyncExitStack
import sys

import bridge as b
import nats
import psycopg


async def slow_project(name,client,consumer,db,stream,prefix):
    """项目一的首条收件被锁住时，项目二跨批次也要能提交，项目一第二条不能抢跑。"""
    async with AsyncExitStack() as stack:
        connections=[await stack.enter_async_context(await b.database(name)) for _ in range(b.CONSUMERS)]
        async with await psycopg.AsyncConnection.connect(
                host="127.0.0.1",port=19432,user="nexus",dbname=name,autocommit=True) as owner:
            await owner.execute("""insert into event_history values(1,101,'USAGE'),(1,102,'USAGE'),(2,101,'USAGE')""")
            # 先只发布第一条，再发第二批。以真实行锁控制时序，排除碰巧按批次顺序完成。
            await db.execute("update nexus_bus.delivery set retry_after=now()+interval '1 hour' where seq=102 or (project=2 and seq=101)")
            assert await b.publish(db,client,stream,prefix,limit=4)==1
            async with asyncio.TaskGroup() as group:
                window=b.Deliveries(connections,group,prefix)
                async with owner.transaction():
                    await owner.execute("select * from nexus_bus.delivery where project=1 and seq=101 for update")
                    assert await window.fetch(consumer)==1
                    await db.execute("update nexus_bus.delivery set retry_after=now() where seq=102 or (project=2 and seq=101)")
                    assert await b.publish(db,client,stream,prefix,limit=4)==2
                    while window.accepted<3:
                        assert await window.fetch(consumer)>0
                    async with asyncio.timeout(2):
                        while True:
                            rows=await db.execute("""select project,seq,consumed is not null from nexus_bus.delivery
                                where seq>=101 order by 1,2""")
                            states=await rows.fetchall()
                            if states[-1][-1]:break
                            await asyncio.sleep(.02)
                    assert states==[(1,101,False),(1,102,False),(2,101,True)],states
                    await window.renew()
                    assert (await consumer.consumer_info()).num_ack_pending>=2
            rows=await db.execute("""select count(consumed),min(consumed) filter(where seq=101) <=
                min(consumed) filter(where seq=102) from nexus_bus.delivery where project=1 and seq>=101""")
            assert await rows.fetchone()==(2,True)
            assert (await consumer.consumer_info()).num_ack_pending==0
            # 有界积压，恢复后不等空轮询。模拟不同项目间交错发布。
            await owner.execute("""insert into event_history
                select 3+i%5,200+i,'CHANGE' from generate_series(1,160)i""")
            limit=8
            elapsed=b.time.monotonic()
            total=0
            async with asyncio.TaskGroup() as group:
                window=b.Deliveries(connections,group,prefix)
                while True:
                    count=await b.publish(db,client,stream,prefix,limit=limit)
                    total+=count
                    limit,delay=b.pace(count,limit,0)
                    if count==0:break
                    assert delay==0
                    await window.fetch(consumer)
                while window.accepted<160:
                    assert await window.fetch(consumer)>0
            assert total==160 and window.high_water<=b.MAX_PENDING and not window.pending
            assert delay>0 and (await consumer.consumer_info()).num_ack_pending==0
            assert (await (await db.execute("select count(*) from nexus_bus.delivery where consumed is null")).fetchone())==(0,)
            print("PASS per-project order and cross-batch progress, 160 receipts, high water",window.high_water,
                  "seconds",round(b.time.monotonic()-elapsed,3))


async def failed_commit(name,client,consumer,db,stream,prefix):
    """提交之前断开数据库。未确认的消息必须重新投递，首条恢复后只能记一次。"""
    async with await psycopg.AsyncConnection.connect(
            host="127.0.0.1",port=19432,user="nexus",dbname=name,autocommit=True) as owner:
        await owner.execute("insert into event_history values(3,999,'CHANGE')")
    assert await b.publish(db,client,stream,prefix)==1
    broken=await b.database(name)
    await broken.close()
    try:
        async with asyncio.TaskGroup() as group:
            assert await b.Deliveries([broken],group,prefix).fetch(consumer)==1
        raise AssertionError("关闭的数据库连接仍能确认")
    except* psycopg.OperationalError:
        pass
    check="select consumed is null from nexus_bus.delivery where project=3 and seq=999"
    assert (await (await db.execute(check)).fetchone())==(True,)
    assert (await consumer.consumer_info()).num_ack_pending==1
    async with asyncio.timeout(15), asyncio.TaskGroup() as group:
        window=b.Deliveries([db],group,prefix)
        while not window.accepted:
            await window.fetch(consumer)
    assert (await (await db.execute(check)).fetchone())==(False,)
    assert b.STATS["redelivered_total"]>=1 and (await consumer.consumer_info()).num_ack_pending==0
    print("PASS database failure before commit, no early ACK and durable redelivery")


async def unmatched(name, client, consumer, db, prefix):
    """主题错配终止，无记录时延迟重投，补齐后才能确认。两类均不能成为伪重复。"""
    async def send(payload):
        await client.publish(prefix+".2",payload)
        msg,=await consumer.fetch(1,timeout=3)
        await b.receive(db,msg,prefix)

    received=b.STATS["received_total"]
    rejected=b.STATS["rejected_total"]
    acks=b.STAGES["ack"].count
    await send(b'{"project":2,"seq":9,"topic":"WRONG"}')
    assert b.STATS["rejected_total"]==rejected+1 and b.STAGES["ack"].count==acks
    await send(b'{"project":2,"seq":777,"topic":"USAGE"}')
    assert b.STATS["received_total"]==received and b.STAGES["ack"].count==acks
    assert b.STATS["deferred_total"]==1
    async with await psycopg.AsyncConnection.connect(
            host="127.0.0.1",port=19432,user="nexus",dbname=name,autocommit=True) as owner:
        await owner.execute("insert into event_history values(2,777,'USAGE')")
    msg,=await consumer.fetch(1,timeout=4)
    assert msg.metadata.num_delivered>=2
    await b.receive(db,msg,prefix)
    assert b.STATS["received_total"]==received+1 and b.STAGES["ack"].count==acks+1
    assert (await consumer.consumer_info()).num_ack_pending==0
    assert (await (await db.execute("select consumed is not null from nexus_bus.delivery where project=2 and seq=777")).fetchone())==(True,)
    duplicates=b.STATS["duplicates_total"]
    await send(b'{"project":2,"seq":777,"topic":"USAGE"}')
    assert b.STATS["received_total"]==received+1 and b.STATS["duplicates_total"]==duplicates+1
    assert b.STAGES["ack"].count==acks+2
    print("PASS wrong topic terminated, missing row redelivered, actual duplicate acknowledged once")


async def verify_metrics():
    """实际读取脱敏的 Prometheus 格式，避免只测进程变量。"""
    async with await asyncio.start_server(b.health,"127.0.0.1",0) as server:
        port=server.sockets[0].getsockname()[1]
        reader,writer=await asyncio.open_connection("127.0.0.1",port)
        writer.write(b"GET /metrics HTTP/1.1\r\nHost: local\r\n\r\n")
        await writer.drain()
        text=(await reader.read()).decode()
        writer.close()
        await writer.wait_closed()
    assert "200 OK" in text and "trial_" not in text and "project=" not in text
    for stage in ("queue","publish","delivery","commit","ack"):
        root="nexus_bus_stage_seconds"
        count=int(re.search(root+'_count{stage="'+stage+'"} ([0-9]+)',text)[1])
        assert count>=160 and f'{root}_bucket{{stage="{stage}",le="+Inf"}} {count}\n' in text
    print("PASS five stage histograms, no project labels")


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
                    async with asyncio.timeout(1.5), asyncio.TaskGroup() as group:
                        assert await b.Deliveries([db],group,prefix).fetch(consumer)==1
                    assert not slow.done() and (await consumer.consumer_info()).num_ack_pending==0
                    await slow
                await slow_project(name,client,consumer,db,stream,prefix)
                await failed_commit(name,client,consumer,db,stream,prefix)
                await unmatched(name,client,consumer,db,prefix)
                await verify_metrics()
            print("PASS concurrent consumption during slow producer")
            print("PASS rollback, backfill, grants, retry, dedup, durable redelivery, tenant check")
        finally:
            async with await b.connect() as cleanup:
                await cleanup.jetstream().delete_stream(stream)


asyncio.run(trial(sys.argv[1]))
