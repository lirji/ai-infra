"""通过已认证的管理 API 创建专用租户。只授权本次创建的项目，冲突时停下。"""
import base64, json, os
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler

os.umask(0o077)
root = Path('.local/nexus-sso')
http = build_opener(ProxyHandler({}))
auth = 'Basic ' + base64.b64encode(('admin:' + os.environ['ADMIN_PASSWORD']).encode()).decode()
for port in (19104,19204):
    base = f'http://127.0.0.1:{port}/admin/v1/'
    with http.open(base + 'sso',timeout=5) as response:
        config = json.load(response)
        if config.get('primary') != 'casdoor' or config['issuer'] != 'http://127.0.0.1:18190':
            raise RuntimeError('请先完成日常控制面切换')
    def post(path, data):
        req = Request(base + 'tenancy' + path, json.dumps(data).encode(),
                      {'Authorization':auth,'Content-Type':'application/json','X-Nexus':'console'})
        with http.open(req,timeout=10) as r:
            return json.load(r)
    marker = root / f'project-{port}'
    if not marker.exists():
        project = post('',dict(code='nexus-sso', title='统一身份工作区',project='运行观察',budget=1))
        with marker.open('x') as out:
            json.dump(project,out)
    ready = root / f'bound-{port}'
    if not ready.exists():
        project = json.loads(marker.read_text())
        post('/nexus-sso',dict(action='FEDERATE',version=1,project=project['project'],
                              role='VIEWER',login='nexus-viewer',subject=(root/'subject').read_text()))
        ready.touch()
    print(port,'只读项目',json.loads(marker.read_text())['project'])
