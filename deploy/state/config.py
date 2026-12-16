"""固定拓扑的本机高可用配置。数据库与仲裁服务只使用现有 pod 的回环地址。"""
import json,secrets
from pathlib import Path
path=Path(".local/docker-secrets")
def write(name,text):
    dest=path/name
    if dest.exists() and dest.read_text()==text:return
    tmp=dest.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.chmod(0o444)
    tmp.replace(dest)
def password(name):
    if not (path/name).exists():
        if Path(".local/state-ha").exists():raise SystemExit("缺少既有 HA 凭据")
        write(name,secrets.token_hex(32))
    return (path/name).read_text()
root=password("patroni-admin")
replica=password("patroni-repl")
redis=(path/"cache-password").read_text()
write("patroni.yml",f"""bootstrap:
  dcs:
    ttl: 20
    loop_wait: 3
    retry_timeout: 5
    maximum_lag_on_failover: 0
    synchronous_mode: true
    postgresql:
      use_pg_rewind: true
      parameters:
        shared_buffers: 64MB
        max_connections: 100
        wal_level: replica
        wal_log_hints: 'on'
  initdb:
    - encoding: UTF8
    - locale: en_US.utf8
    - data-checksums
  pg_hba:
    - local all all trust
    - host replication replica 127.0.0.1/32 scram-sha-256
    - host all nexus 127.0.0.1/32 trust
    - host all all 127.0.0.1/32 scram-sha-256
postgresql:
  authentication:
    superuser:
      username: postgres
      password: {root}
    replication:
      username: replica
      password: {replica}
""")
for n in [1,2]:
    write(f"cache{n}",f"""bind 127.0.0.1
port {46380+n}
requirepass {redis}
masterauth {redis}
replica-announce-ip 127.0.0.1
replica-announce-port {46380+n}
maxmemory 96mb
maxmemory-policy allkeys-lru
save ""
appendonly no
dir /data
""" + ("replicaof 127.0.0.1 46381\n" if n==2 else ""))
for n in [1,2,3]:
    write(f"sentinel{n}",f"""bind 127.0.0.1
port {46480+n}
requirepass {redis}
dir /data
sentinel announce-ip 127.0.0.1
sentinel announce-port {46480+n}
sentinel monitor nexus-cache 127.0.0.1 46381 2
sentinel auth-pass nexus-cache {redis}
sentinel down-after-milliseconds nexus-cache 5000
sentinel failover-timeout nexus-cache 30000
sentinel parallel-syncs nexus-cache 1
""")
services={}
def service(name,image,limit,mount,**params):
    services[name]=dict(image=image,network_mode="service:pod",restart="unless-stopped",
        security_opt=["no-new-privileges:true"],mem_limit=limit,volumes=[name+":"+mount],
        logging={"options":{"max-size":"5m","max-file":"2"}},**params)
peers=",".join(f"n{i}=http://127.0.0.1:{19640+i}" for i in range(1,4))
for n in [1,2,3]:
    client=f"http://127.0.0.1:{19630+n}"
    peer=f"http://127.0.0.1:{19640+n}"
    service(f"dcs{n}","registry.k8s.io/etcd:3.6.8-0","192m","/state",entrypoint=["/usr/local/bin/etcd"],
        command=[f"--name=n{n}","--data-dir=/state","--listen-client-urls="+client,"--advertise-client-urls="+client,
                 "--listen-peer-urls="+peer,"--initial-advertise-peer-urls="+peer,"--initial-cluster="+peers,
                 "--initial-cluster-token=nexus-state","--auto-compaction-retention=1h"])
for n in [1,2]:
    db=f"127.0.0.1:{19530+n}"
    api=f"127.0.0.1:{19540+n}"
    service(f"pg{n}","nexus-local/patroni:16","448m","/var/lib/postgresql/data",stop_grace_period="45s",
        depends_on=["dcs1","dcs2","dcs3"],secrets=[dict(source="patroni.yml",target="/etc/patroni.yml")],
        environment=dict(PATRONI_SCOPE="nexus-main",PATRONI_NAME=f"pg{n}",
        PATRONI_ETCD3_HOSTS="127.0.0.1:19631,127.0.0.1:19632,127.0.0.1:19633",
        PATRONI_POSTGRESQL_DATA_DIR="/var/lib/postgresql/data/cluster",PATRONI_POSTGRESQL_LISTEN=db,
        PATRONI_POSTGRESQL_CONNECT_ADDRESS=db,PATRONI_RESTAPI_LISTEN=api,PATRONI_RESTAPI_CONNECT_ADDRESS=api))
nodes=["cache1","cache2","sentinel1","sentinel2","sentinel3"]
for name in nodes:
    sentinel=name.startswith("sentinel")
    service(name,"redis:7-alpine","64m" if sentinel else "160m","/data",user="redis",
        entrypoint=["sh","-ec"],secrets=[dict(source=name,target="initial"),"cache-password"],
        command=["if [ ! -s /data/run.conf ];then cp /run/secrets/initial /data/run.conf;chmod 600 /data/run.conf;fi;exec redis-server /data/run.conf"+(" --sentinel" if sentinel else "")])
write("services.json",json.dumps(dict(services=services,volumes={n:{} for n in services},
    secrets={n:dict(file="../../.local/docker-secrets/"+n) for n in nodes+["cache-password","patroni.yml"]}),indent=2))
