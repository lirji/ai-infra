"""无网络的事件收件门禁，实际提交与重投另由 deploy/bus/drill 验证。"""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/bus"))
from bus_receipts import Result, record


class Database:
    def __init__(self,count=1,row=None):
        self.autocommit=True
        self.count=count
        self.row=row
        self.calls=0

    async def execute(self,query,values):
        self.calls+=1
        if self.calls==1:
            assert query.startswith("update ") and values==(2,9,"USAGE")
            return SimpleNamespace(rowcount=self.count)
        assert self.calls==2 and query.startswith("select ") and values==("USAGE",2,9)
        return self

    async def fetchone(self):
        return self.row


async def main():
    valid=b'{"seq":9,"project":2,"topic":"USAGE"}'
    for count,saved,expected in (
        (1,None,Result.FIRST),(0,(True,True),Result.DUPLICATE),
        (0,(False,True),Result.REJECTED),(0,(False,False),Result.REJECTED),
        (0,None,Result.DEFERRED),(0,(True,False),Result.DEFERRED)
    ):
        db=Database(count,saved)
        assert await record(db,"events.2",valid,"events") is expected
        assert db.calls==2-count
    for msg in (b"null",b"[]",valid[:-1],valid.replace(b"9",b"true"),
                valid.replace(b"2",b"1"),valid.replace(b"9",b"0,"+b'"seq":9'),
                valid.replace(b"9",b"9"*30),valid.replace(b"USAGE",b""),valid.replace(b"USAGE",b"\\u0000")):
        db=Database()
        assert await record(db,"events.2",msg,"events") is Result.REJECTED and db.calls==0
    for count,auto in ((1,False),(-1,True),(2,True)):
        db=Database(count)
        db.autocommit=auto
        try:
            await record(db,"events.2",valid,"events")
        except RuntimeError:
            continue
        raise AssertionError("不得确认未提交或受影响行数异常的收件")
    print("PASS event receipt outcomes, commit boundary, duplicates, missing rows and invalid identities")


if __name__=="__main__":
    asyncio.run(main())
