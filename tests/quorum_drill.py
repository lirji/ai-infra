"""仅允许随机测试流，使用真实集群的发布确认及按序号读取。"""
import asyncio
import re
import sys
import bridge as b

name, action = sys.argv[1:]
assert re.fullmatch("DRILL_[0-9a-f]{12}",name) and b.REPLICAS==3


async def probe():
    for i in range(40):
        try:
            async with await b.connect() as nc:
                js = nc.jetstream(timeout=2)
                if action=="create":
                    await js.add_stream(b.StreamConfig(name=name,subjects=[name],
                        storage=b.StorageType.FILE,num_replicas=3,max_bytes=1048576,max_age=300))
                    await js.publish(name,b"first",headers={"Nats-Msg-Id":name+"1"})
                state=(await js.stream_info(name)).cluster
                if not state.leader:
                    raise RuntimeError("选主中")
                if action=="create":
                    print(state.leader)
                elif action=="verify":
                    assert (await js.get_msg(name,seq=1)).data==b"first"
                    ack=await js.publish(name,b"second",headers={"Nats-Msg-Id":name+"2"})
                    assert ack.seq==2
                    print("new leader",state.leader,"confirmed",ack.seq)
                elif action=="cleanup":
                    if sum(x.current and not x.offline for x in state.replicas or [])!=2:
                        raise RuntimeError("等待副本追平")
                    assert (await js.get_msg(name,seq=2)).data==b"second"
                    assert await js.delete_stream(name)
                    print("3 replicas current, stream removed")
                return
        except AssertionError:
            raise
        except Exception:
            if i==39:
                raise
            await asyncio.sleep(1)


asyncio.run(probe())
