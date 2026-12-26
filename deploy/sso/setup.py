"""仅为本机 Ai-Infra 日常实例开通独立身份域。重复运行不得覆盖现有账号或重新授予已撤销的权限。"""
from branding import appearance
import argparse, base64, hashlib, json, os, secrets, shutil, subprocess, time, uuid
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
from urllib.parse import urlencode

parser = argparse.ArgumentParser()
parser.add_argument('--platform-admin', action='store_true', help='在已完成绑定的本机控制台开通专用管理员')
args = parser.parse_args()
os.umask(0o077)
os.chdir(Path(__file__).resolve().parents[2])
root = Path('.local/nexus-sso')
root.mkdir(mode=0o700, exist_ok=True)
if root.is_symlink() or root.stat().st_mode & 0o077:
    raise RuntimeError('身份目录必须私有')
if args.platform_admin:
    if not all((root/name).is_file() for name in ('bound-19104','bound-19204','grant','enabled')):
        raise RuntimeError('请先完成双控制台项目绑定')
    if (root/'platform.ready').exists():
        raise RuntimeError('已执行过管理员开通，请核对已有配置，禁止重复授权')
source = Path(os.getenv('AUTH_PLATFORM_SOURCE', '../LLM/auth-platform')).resolve()
issuer = 'http://127.0.0.1:18190'
app, org = 'nexus-console', 'nexus'
http = build_opener(ProxyHandler({}))

def run(*args, stdin=None):
    return subprocess.run(args, input=stdin, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()

def compose(*args, stdin=None):
    return run('docker', 'compose', '-f', 'deploy/sso/compose.yaml', *args, stdin=stdin)

def sql(db, statement):
    return compose('exec', '-T', 'db', 'psql', '-XAtq', '-v', 'ON_ERROR_STOP=1',
                   '-U', 'postgres', '-d', db, stdin=statement)

def save(name, value, shared=False):
    path = root / name
    if path.exists():
        if path.is_symlink() or path.read_text() != value:
            raise RuntimeError('拒绝覆盖已有配置 ' + name)
    else:
        with path.open('x') as f:
            f.write(value)
    # Docker Desktop 只读挂载给容器内独立 UID，宿主父目录始终为 0700。
    path.chmod(0o444 if shared else 0o600)

def secret(name, factory=lambda: secrets.token_urlsafe(36)):
    if not (root / name).exists():
        save(name, factory())
    return (root / name).read_text()

def uid(name):
    return secret(name, lambda: str(uuid.uuid4()))

def request(url, body=None, auth=None):
    headers = {'Content-Type': 'application/json'}
    if auth:
        headers['Authorization'] = auth
    with http.open(Request(url, None if body is None else json.dumps(body).encode(), headers), timeout=8) as r:
        return json.load(r)

def wait(url):
    for _ in range(90):
        try:
            return request(url)
        except OSError:
            time.sleep(1)
    raise RuntimeError('依赖未就绪 ' + url)

if run('git', '-C', source, 'rev-parse', 'HEAD') != 'e71b86aac5a2f7d644bc18f9c0a9c23da87f550f':
    raise RuntimeError('请使用已验证的 auth-platform 版本')
image = os.getenv('NEXUS_CASDOOR_CALLBACK_IMAGE', 'nexus-local/casdoor:u1')
if run('docker','image','inspect',image,'--format','{{index .Config.Labels "ai.nexus.casdoor.revision"}}') != 'nexus-u1-7071e1477a573705ed68a58290daaa8fa112c9f9169a66fe10f3f4799915f182':
    raise RuntimeError('需要通过回调验证的 Casdoor U1')
if image != 'nexus-local/casdoor:u1':
    run('docker', 'tag', image, 'nexus-local/casdoor:u1')
save('db', secret('db'), True)
save('graph.env', 'SPICEDB_DATASTORE_ENGINE=postgres\nSPICEDB_DATASTORE_CONN_URI=postgres://graph:' +
     secret('graph.password') + '@127.0.0.1:5432/graph?sslmode=disable\nSPICEDB_GRPC_PRESHARED_KEY=' + secret('graph.key') + '\n')
compose('up','-d','--wait','db')
if (root/'admin.ready').exists() and sql('postgres',"""SELECT count(*) FROM pg_database
        WHERE datname IN ('casdoor','governance','graph')""") != '3':
    raise RuntimeError('日常身份库缺失，请先恢复对应卷，禁止静默重建')
for name in ('casdoor', 'governance', 'graph'):
    password = secret(name + '.password')
    if not sql('postgres', f"SELECT 1 FROM pg_roles WHERE rolname='{name}'"):
        sql('postgres', f"CREATE ROLE {name} LOGIN PASSWORD '{password}';")
    if not sql('postgres', f"SELECT 1 FROM pg_database WHERE datname='{name}'"):
        sql('postgres', f"CREATE DATABASE {name} OWNER {name};")
save('app.conf', f"""appname = casdoor
httpport = 18190
runmode = prod
driverName = postgres
dataSourceName = "user=casdoor password={secret('casdoor.password')} host=127.0.0.1 port=5432 sslmode=disable dbname=casdoor"
dbName = casdoor
tableNamePrefix =
showSql = false
origin = "{issuer}"
originFrontend = "{issuer}"
isDemoMode = false
""", True)
compose('up','-d','casdoor')
if wait(issuer + '/.well-known/openid-configuration')['issuer'] != issuer:
    raise RuntimeError('签发方不一致')
print('Casdoor ready')
admin = json.loads(sql('casdoor', """SELECT json_build_array(client_id,client_secret)
    FROM application WHERE owner='admin' AND name='app-built-in';"""))
authorization = 'Basic ' + base64.b64encode(':'.join(admin).encode()).decode()

def casdoor(path, body=None):
    data = request(issuer + '/api/' + path, body, authorization)
    if data.get('status') != 'ok':
        raise RuntimeError('Casdoor 拒绝操作 ' + path.split('?')[0])
    return data.get('data')

if not (root / 'admin.ready').exists():
    form = urlencode(dict(userOwner='built-in',userName='admin',newPassword=secret('admin.password')))
    headers = {'Authorization':authorization}
    with http.open(Request(issuer + '/api/set-password', form.encode(),headers), timeout=8) as r:
        if json.load(r).get('status') != 'ok':
            raise RuntimeError('初始管理账号未完成密码轮换')
    save('admin.ready','1')

def create(kind, owner, name, **fields):
    path = 'get-' + kind + '?' + urlencode(dict(id=owner + '/' + name))
    if not casdoor(path):
        casdoor('add-' + kind, dict(owner=owner, name=name, **fields))
    data = casdoor(path)
    for key in ('id','isAdmin','organization','clientId','redirectUris','enableSignUp','enableSigninSession','enableAutoSignin','cert'):
        if key in fields and data.get(key) != fields[key]:
            raise RuntimeError('现有对象不匹配 ' + kind + '/' + key)

create('organization','admin',org,displayName='Ai-Infra',passwordType='bcrypt',
       passwordOptions=['AtLeast8'],accountItems=[])
create('cert',org,'nexus-signing',displayName='Nexus JWT',scope='JWT',type='x509',
       cryptoAlgorithm='RS256',bitSize=2048,expireInYears=3)
create('application','admin',app,displayName='Ai-Infra 控制台',organization=org,clientId=app,
       clientSecret=secret('client.secret'),cert='nexus-signing',isShared=False,enablePassword=True,
       enableSignUp=False,enableSigninSession=True,enableAutoSignin=True,grantTypes=['authorization_code'],
       redirectUris=[f'http://127.0.0.1:{port}/' for port in (19104,19204)],
       signinMethods=[dict(name='Password',displayName='Password',rule='All')],providers=[],
       expireInHours=1,refreshExpireInHours=2,tokenFormat='JWT-Custom',tokenSigningMethod='RS256',
       tokenFields=['Owner','Name','DisplayName'], **appearance())
create('user',org,'nexus-viewer',id=uid('subject'),displayName='项目观察员',type='normal-user',
       password=secret('viewer.password'),isAdmin=False,signupApplication=app)
print('Casdoor application ready')

def props(values):
    return ''.join(f'{k}={v}\n' for k,v in values.items())

jar = root / 'server.jar'
if not jar.exists():
    shutil.copyfile(source / 'auth-platform-server/target/auth-platform-server-0.1.0-SNAPSHOT.jar', jar)
    jar.chmod(0o444)
database = {'jdbc.url':'jdbc:postgresql://127.0.0.1:18192/governance','jdbc.username':'governance',
            'jdbc.password':secret('governance.password')}
save('database.properties',props(database))
tenant, member = uid('tenant'), uid('member')
if not (root / 'membership.ready').exists():
    save('bootstrap.properties',props({
        'command.id':uid('command'),'operator.ref':'nexus-local','tenant.id':tenant,
        'tenant.code':'nexus-'+tenant,'principal.id':uid('principal'),'issuer':issuer,
        'subject':uid('subject'),'membership.id':member,'valid.from':'2026-01-01T00:00:00Z',
        'source.system':'ai-infra','source.tenant.ref':tenant,'source.subject.ref':'nexus-viewer'}))
    run('java','-Dloader.main=com.lrj.authz.governance.cli.GovernanceCli','-cp',jar,
        'org.springframework.boot.loader.launch.PropertiesLauncher','bootstrap',
        root/'database.properties',root/'bootstrap.properties')
    save('membership.ready','1')
if not (root / 'graph.ready').exists():
    compose('run','--rm','--no-deps','graph','datastore','migrate','head')
    compose('up','-d','graph')
    schema = (source/'auth-platform-core/src/main/resources/schemas/governance-p3.zed').read_text()
    for attempt in range(45):
        try:
            request('http://127.0.0.1:18193/v1/schema/write',{'schema':schema},'Bearer '+secret('graph.key'))
            break
        except OSError:
            if attempt == 44:
                raise
            time.sleep(1)
    save('graph.ready','1')
service = secret('service.token')
authority = {'read-timeout-ms':2500,'issuer':issuer,'jwks.uri':issuer+'/.well-known/jwks',
             'audience':app,'client.id':app,'client.secret':secret('client.secret'),
             'version-probe.client.id':admin[0],'version-probe.client.secret':admin[1]}
server = {'service.count':1,'service.1.id':'ai-infra-control','service.1.application-id':'ai-infra',
          'service.1.environment':'local','service.1.operation':'context.resolve',
          'service.1.credential-sha256':hashlib.sha256(service.encode()).hexdigest(),
          'graph.http':'http://127.0.0.1:8443','graph.key':secret('graph.key'),
          'scope.graph.http':'http://127.0.0.1:8443','scope.graph.key':secret('graph.key'),
          'access.check.callers':'ai-infra-control','scope.check.callers':'ai-infra-control',
          'scope.owner.ai-infra':'ai_infra_project'}
server.update({'service.1.user.'+k:v for k,v in authority.items()})
save('server.properties',props(database|server).replace(':18192/',':5432/'))
save('scope.properties',props(database|server).replace(':8443',':18193'))
save('owner',casdoor('get-user?id=built-in%2Fadmin')['id'])
compose('up','-d','graph','governance')
for workspace in ('native','docker'):
    settings = dict(NEXUS_OIDC_MODE='auth-platform-local',NEXUS_OIDC_CLIENT=app,NEXUS_OIDC_AUDIENCE=app,
                    NEXUS_OIDC_ISSUER=issuer,NEXUS_AUTH_TENANT=tenant,NEXUS_AUTH_ORG=org,
                    NEXUS_AUTH_URL='http://127.0.0.1:18191',NEXUS_AUTH_SERVICE_TOKEN=service,
                    NEXUS_AUTH_MONITOR_ENFORCE='nexus-sso',NEXUS_AUTH_SESSION_KEYS=workspace+':'+
                    secret(workspace+'.key', lambda:base64.b64encode(secrets.token_bytes(32)).decode()))
    save(workspace+'.env',props(settings),workspace=='docker')
print('本机身份服务已配置')

# 只有明确要求时才开通应用管理员。独立身份不具有 Casdoor 系统管理权限。
if args.platform_admin:
    login = 'nexus-admin'
    subject = uid('platform.subject')
    principal = uid('platform.principal')
    membership = uid('platform.member')
    create('user',org,login,id=subject,displayName='Nexus 平台管理员',type='normal-user',
           password=secret('platform.password'),isAdmin=False,signupApplication=app)
    save('platform.properties',props({
        'command.id':uid('platform.command'),'operator.ref':'nexus-local','tenant.id':tenant,
        'tenant.code':'nexus-'+tenant,'principal.id':principal,'issuer':issuer,
        'subject':subject,'membership.id':membership,'valid.from':'2026-01-01T00:00:00Z',
        'source.system':'ai-infra','source.tenant.ref':tenant,'source.subject.ref':login}))
    run('java','-Dloader.main=com.lrj.authz.governance.cli.GovernanceCli','-cp',jar,
        'org.springframework.boot.loader.launch.PropertiesLauncher','bootstrap',
        root/'database.properties',root/'platform.properties')
    uid('platform.grant-command')
    uid('platform.grant-source')
    secret('platform.start',lambda:str(int(time.time())))
    run('deploy/sso/bind','platform')
    # 投影成功后才写入两端共用的绑定。普通 setup 不得恢复被移除的配置。
    save('platform.env',props({'NEXUS_AUTH_LOCAL_ADMIN':f'{subject}:{principal}:{membership}:1'}))
    save('platform.ready','1')
    print('nexus-admin 已开通，请重新加载本机双控制面')
