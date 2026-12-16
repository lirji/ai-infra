"""在临时备库容器内轮询代理。确认实际提交与读取，重连时仅重放幂等测试行。"""
import time
import os
import yaml
import psycopg2

with open("/etc/patroni.yml") as config:
    password = yaml.safe_load(config)["postgresql"]["authentication"]["superuser"]["password"]
start = time.monotonic()
attempts = 0
while time.monotonic() - start < 85:
    attempts += 1
    try:
        conn = psycopg2.connect(host="127.0.0.1" if os.getenv("PGPORT")=="19532" else "proxy",port=19432,user="postgres",dbname="postgres",
                                password=password,connect_timeout=2,options="-c statement_timeout=2000")
        try:
            with conn, conn.cursor() as cur:
                cur.execute("insert into ha_check values (2) on conflict do nothing")
            with conn, conn.cursor() as cur:
                cur.execute("select array_agg(id order by id),pg_is_in_recovery() from ha_check")
                if cur.fetchone()!=([1,2], False):
                    raise RuntimeError("缺少已确认记录或代理误连备库")
            print("代理写入及回读成功，重连尝试",attempts,flush=True)
            break
        finally:
            conn.close()
    except (psycopg2.OperationalError,psycopg2.errors.ReadOnlySqlTransaction):
        time.sleep(.2)
else:
    raise TimeoutError("代理未恢复可写")
