"""生成本机三节点配置。只允许读取原有事件凭据，路由使用独立随机密码。"""
import json
from pathlib import Path
import secrets

root = Path(".local/docker-secrets")
token = (root/"bus-token").read_text().strip()
route = root/"bus-route"
if not route.exists():
    if Path(".local/quorum").exists():
        raise SystemExit("缺少原有路由凭据")
    route.write_text(secrets.token_hex(32))
    route.chmod(0o400)
password = route.read_text().strip()
nodes = range(1,4)
services = {"jetstream": {"profiles":["standalone-events"]},
            "event-bridge":{"environment":{"NEXUS_BUS_CLUSTER":"1"}}}
config = dict(services=services,volumes={},secrets={})
for i in nodes:
    name = f"js{i}"
    peers = [f"nats-route://route:{password}@127.0.0.1:{19740+j}" for j in nodes if i!=j]
    content = f"""server_name: {name}
listen: 127.0.0.1:{19242+i}
http: 127.0.0.1:{19283+i}
authorization {{ token: "{token}" }}
jetstream {{
  store_dir: /tmp/jetstream-data
  max_memory_store: 16MB
  max_file_store: 192MB
}}
cluster {{
  name: nexus_events
  listen: 127.0.0.1:{19740+i}
  authorization {{ user: route, password: "{password}" }}
  routes: {json.dumps(peers)}
}}
"""
    path = root/name
    if not path.exists():
        path.write_text(content)
        path.chmod(0o444)
    elif path.read_text()!=content:
        raise SystemExit("已有节点配置不匹配")
    config["secrets"][name] = dict(file="../../.local/docker-secrets/"+name)
    config["volumes"][name] = {}
    services[name]=dict(image="nats@sha256:b270f5e2428354c0335612694d7dd2fb588148e567a5757fdff325ef9c9332e6",
        network_mode="service:pod",user="10001",read_only=True,mem_limit="160m",
        restart="unless-stopped",secrets=[name],volumes=[name+":/tmp"],
        entrypoint=["/usr/local/bin/nats-server","-c","/run/secrets/"+name],
        logging={"options":{"max-size":"5m","max-file":"2"}},
        healthcheck=dict(test=["CMD","wget","-qO-",f"http://127.0.0.1:{19283+i}/healthz?js-enabled-only=true"],
                         interval="5s",retries=12))
(root/"quorum.json").write_text(json.dumps(config,indent=2))
