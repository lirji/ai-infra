"""仅检查本机数据库与缓存拓扑，避免在运行中的账本上制造故障。"""
import subprocess,json
from pathlib import Path

def check(node,*args):
    return subprocess.check_output(["docker","exec","nexus-openai-"+node+"-1",*args],text=True,timeout=8).strip()

def redis(port,*args):
    return check("sentinel1","sh","-ec",'export REDISCLI_AUTH=$(cat /run/secrets/cache-password);exec redis-cli "$@"',"sh","-p",str(port),*args)

def verify():
    client=("/usr/local/bin/etcdctl","--endpoints=http://127.0.0.1:19631")
    health=json.loads(check("dcs1",*client,"endpoint","health","--cluster","-w","json"))
    assert len(health)==3 and all(h["health"] for h in health)
    sync=json.loads(check("dcs1",*client,"get","/service/nexus-main/sync","--print-value-only"))
    leader=sync["leader"]
    assert {leader,sync["sync_standby"]}=={"pg1","pg2"}
    port="1953"+leader[-1]
    assert check("db","psql","-XAtc","select inet_server_port(),pg_is_in_recovery()")==port+"|f"
    assert check(leader,"psql","-p",port,"-U","postgres","-XAtc",
        "select count(*) from pg_stat_replication where sync_state='sync' and state='streaming'")== "1"
    print("etcd 3/3, PostgreSQL",leader,"同步备库",sync["sync_standby"])
    if Path(".local/pitr").exists():
        check("backup","sh","/backup/check")
        assert check(leader,"psql","-p",port,"-U","postgres","-XAtc",
            """select count(*) from pg_stat_replication where application_name='pg_receivewal'
               and state='streaming' and pg_wal_lsn_diff(pg_current_wal_flush_lsn(),flush_lsn)<16777216""")=="1"
        print("已校验基线存在，WAL 接收进程在线，落后不足一个 16 MiB 段")
    ports=set()
    for node in (46481,46482,46483):
        assert redis(node,"sentinel","ckquorum","nexus-cache").startswith("OK")
        ports.add(int(redis(node,"sentinel","get-master-addr-by-name","nexus-cache").splitlines()[-1]))
    assert len(ports)==1 and ports<={46381,46382}
    primary=ports.pop()
    assert redis(primary,"role").splitlines()[0]=="master"
    follower=redis(46381+46382-primary,"info","replication")
    assert "master_link_status:up" in follower and f"master_port:{primary}" in follower
    print("Sentinel 3/3, Redis",primary,"复制正常")

if __name__=="__main__" and Path(".local/state-ha").exists():verify()
