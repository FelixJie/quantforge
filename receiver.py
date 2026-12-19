"""Install once on the existing Linux QuantForge host. Python 3.6+, standard library."""
import os, sys, json, time, re, shutil, subprocess, tempfile, hashlib, zipfile, fcntl, io, ipaddress
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler, urlopen

BASE = Path('/opt/quantforge')
UNIT = 'quantforge.service'
STATE = Path('/opt/.quantforge-releases')
AGENT = STATE/'receiver.py'
TREES = ['src/quantforge','web/dist']
REPO = 'FelixJie/quantforge'
BRANCH = 'qf-production'
TIMER = 'quantforge-release.timer'
TARGET = '127.0.0.1'
PYTHON = '/usr/bin/python3'

def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)

def cmd(*args):
    return subprocess.check_output([str(x) for x in args], timeout=90).decode().strip()

def service(action):
    cmd('systemctl',action,UNIT)

def identity():
    require(BASE.resolve()==BASE and (BASE/'src/quantforge/api/app.py').is_file()
            and (BASE/'web/dist/index.html').is_file() and (BASE/'.venv/bin/python').is_file()
            and (BASE/'.env').is_file() and (BASE/'data').is_dir(),
            '未找到匹配的 /opt/quantforge 生产安装，请勿强制更新。')
    def prop(k):
        return cmd('systemctl','show',UNIT,'-p',k).split('=',1)[1]
    require(prop('WorkingDirectory')==str(BASE) and str(BASE/'.venv/bin/') in prop('ExecStart')
            and 'quantforge.api.app:app' in prop('ExecStart'), '服务路径不匹配。')
    user=prop('User')
    require(user and re.fullmatch('[a-zA-Z_][a-zA-Z0-9_-]*',user) and cmd('id','-u',user)!='0',
            '服务运行账号须为非 root。')
    for rel in TREES:
        d=BASE/rel
        require(d.is_dir() and d.resolve()==d and d.stat().st_dev==STATE.parent.stat().st_dev,
                '不是同盘普通目录：'+rel)
    return user

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

def fetch(path,port=80):
    op=build_opener(ProxyHandler({}),NoRedirect())
    url='http://127.0.0.1:'+str(port)+path
    print('本机检查 '+url,flush=True)
    with op.open(Request(url,headers={'Host':TARGET,'Cache-Control':'no-cache'}),timeout=12) as r:
        require(r.status==200,'HTTP 检查失败')
        return r.read(12*1024*1024)

def health(expected=None):
    require(json.loads(fetch('/api/system/health',8000))['status']=='ok','后端健康检查失败')
    require(json.loads(fetch('/api/system/info'))['name']=='QuantForge','反向代理未返回 QuantForge')
    page=fetch('/')
    require(b'id="app"' in page,'主页检查失败')
    if expected is not None:
        require(page==expected,'线上主页与发布包不一致')
        assets=re.findall(rb'(?:src|href)="(/assets/[^"]+)"',page)
        require(assets,'没有入口资源')
        for ref in assets:
            url=ref.decode('ascii')
            require(re.fullmatch(r'/assets/[A-Za-z0-9_.-]+',url) and fetch(url)==(BASE/'web/dist'/url[1:]).read_bytes(),'入口资源校验失败')
    return page

def wait_ready(expected):
    for i in range(36):
        try:
            health(expected)
            service('is-active')
            return
        except Exception:
            if i==35:
                raise
            time.sleep(2)

def dependencies(user,project):
    program="""import sys, tomllib, importlib.metadata as md, importlib.util
from pathlib import Path
assert sys.version_info>=(3,12), 'Python 3.12+ required'
assert Path(importlib.util.find_spec('quantforge').origin).resolve()==Path('/opt/quantforge/src/quantforge/__init__.py'), 'Expected editable installation'
try:
    from packaging.requirements import Requirement
except ImportError:
    from pip._vendor.packaging.requirements import Requirement
p=tomllib.loads(sys.stdin.read())['project']
bad=[]
for item in p['dependencies']+p['optional-dependencies']['api']+['email-validator']:
    r=Requirement(item)
    try: v=md.version(r.name)
    except md.PackageNotFoundError: v=None
    if not v or not r.specifier.contains(v,prereleases=True): bad.append(item)
if bad: sys.exit('缺失或版本不符：'+', '.join(bad))
"""
    subprocess.run(['runuser','-u',user,'--',str(BASE/'.venv/bin/python'),'-I','-c',program],
                   input=project,cwd=str(BASE),check=True,timeout=45)

def remote(url,limit):
    step=url.split('?')[0].split('/')[-1]
    print('GitHub 请求：'+step,flush=True)
    try:
        data=subprocess.check_output(['curl','-q','-4','-fsS','--proto','=https',
              '--retry','2','--retry-delay','3','--connect-timeout','12',
              '--max-time','90','--max-filesize',str(limit),
              '-H','Accept: application/vnd.github.raw+json',url],timeout=285)
        require(len(data)<=limit,'远端文件过大')
        return data
    except Exception as exc:
        raise RuntimeError('GitHub 请求失败 '+step+' '+str(exc)) from exc

def release():
    base='https://api.github.com/repos/'+REPO+'/contents/{0}?ref='+BRANCH
    meta=json.loads(remote(base.format('release.json'),4096))
    if meta=={'format':1,'sequence':0,'state':'waiting-for-approval'}:
        return meta,base
    require(meta['format']==1 and type(meta['sequence']) is int and 0<meta['sequence']<10**9
            and re.fullmatch('[a-f0-9]{40}',meta['source']) and re.fullmatch('[a-f0-9]{64}',meta['sha256']),
            '版本文件异常')
    return meta,base

def unpack(raw,meta):
    require(hashlib.sha256(raw).hexdigest()==meta['sha256'],'发布包 SHA256 不匹配')
    files={}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        members=z.infolist()
        require(len(members)<6000 and sum(i.file_size for i in members)<96*1024**2,'发布包超限')
        for info in members:
            rel=info.filename
            require(len(rel)<400 and all(p and not p.startswith('.') and '\\' not in p for p in rel.split('/'))
                    and rel not in files and not info.is_dir() and
                    (rel in ('pyproject.toml','config/default.yaml','config/macro_events.json','plugins/logger_plugin.py')
                     or (rel.startswith(('src/quantforge/','strategies/examples/')) and rel.endswith('.py'))
                     or (rel.startswith('strategies/yaml/') and rel.endswith('.yaml'))
                     or (rel.startswith('web/dist/') and Path(rel).suffix in
                        ('.html','.js','.css','.svg','.woff','.woff2','.ttf','.png','.json'))),
                    '发布包路径异常')
            files[rel]=z.read(info)
    require('src/quantforge/api/app.py' in files and 'web/dist/index.html' in files,'发布包不完整')
    return files,files.pop('pyproject.toml')

def stage(files,work):
    adds=[]
    for rel,data in files.items():
        live=BASE/rel
        if not any(rel.startswith(r+'/') for r in TREES):
            require(live.resolve()==live and not live.is_symlink(),'存在链接，请手动检查：'+rel)
            if live.exists():
                require(live.is_file(),'无法保留：'+rel)
                continue
            adds.append(rel)
        dst=work/'new'/rel
        dst.parent.mkdir(parents=True,exist_ok=True)
        dst.write_bytes(data)
        dst.chmod(0o644)
    return adds

def atomic(path,data):
    tmp=path.with_name(path.name+'.tmp')
    require(not tmp.is_symlink(),'临时路径异常')
    tmp.write_bytes(data)
    tmp.replace(path)

def restore(work):
    service('stop')
    for rel in TREES:
        old=work/'old'/rel
        if not old.exists():
            continue
        cur=BASE/rel
        require(cur.parent.resolve()==cur.parent,'恢复目录异常')
        if cur.exists():
            out=work/'replaced'/rel
            out.parent.mkdir(parents=True,exist_ok=True)
            cur.rename(out)
        old.rename(cur)
    for rel in json.loads((work/'added.json').read_text()):
        dst=BASE/rel
        if dst.resolve()==dst and dst.is_file() and os.path.samefile(str(dst),str(work/'new'/rel)):
            dst.unlink()
    service('start')
    wait_ready((work/'previous.html').read_bytes())
    (work/'rolled-back').touch()

def activate(work,files,meta):
    try:
        service('stop')
        for rel in TREES:
            old=work/'old'/rel
            old.parent.mkdir(parents=True,exist_ok=True)
            live=BASE/rel
            require(live.resolve()==live,'更新目录异常')
            live.rename(old)
            (work/'new'/rel).rename(live)
        for rel in json.loads((work/'added.json').read_text()):
            live=BASE/rel
            require(live.resolve()==live and not live.exists(),'更新期间目标变更：'+rel)
            live.parent.mkdir(parents=True,exist_ok=True)
            os.link(str(work/'new'/rel),str(live))
        service('start')
        wait_ready(files['web/dist/index.html'])
        status=json.dumps({'source':meta['source'],'sequence':meta['sequence']}).encode()
        flag=BASE/'web/dist/qf-release.json'
        require(flag.parent.resolve()==flag.parent and not flag.is_symlink(),'版本标记路径异常')
        stamp=work/'qf-release.json'
        stamp.write_bytes(status)
        stamp.replace(flag)
        require(fetch('/qf-release.json')==status,'版本标记验证失败')
        (work/'complete').touch()
    except BaseException:
        print('发布未通过，恢复原代码。',flush=True)
        try:
            restore(work)
            print('已恢复，健康检查通过。',flush=True)
        except BaseException as err:
            raise RuntimeError('自动恢复未完成，请检查 quantforge.service 和备份 '+str(work)) from err
        raise

def highest():
    return max([0]+[int(p.name) for p in STATE.iterdir() if p.name.isdigit() and p.is_dir()])

def sync(check_only=False):
    meta,url=release()
    sequence=meta['sequence']
    last=highest()
    if sequence==0:
        require(not last,'远端编号落后于当前版本')
        if check_only:
            identity()
            service('is-active')
            require(health()==(BASE/'web/dist/index.html').read_bytes(),'站点与服务路径不匹配')
        print('等待批准首个版本，线上代码未变更。')
        return
    if last and not (STATE/str(last)/'complete').exists() and not (STATE/str(last)/'rolled-back').exists():
        raise RuntimeError('上次发布中断，请先检查备份 '+str(STATE/str(last)))
    if sequence<=last and not check_only:
        require(sequence==last and (STATE/str(last)/'source').read_text()==meta['source'],'拒绝旧版本或重复编号')
        require((STATE/str(last)/'complete').exists() and not (STATE/str(last)/'rolled-back').exists(),'该版本曾失败或已回退，等待新发布编号')
        print('版本已发布：',meta['source'])
        return
    user=identity()
    service('is-active')
    previous=health()
    require(previous==(BASE/'web/dist/index.html').read_bytes(),'站点主页与 /opt/quantforge 不匹配。')
    require(shutil.disk_usage(str(BASE)).free>180*1024**2,'可用空间低于 180 MiB。')
    files,project=unpack(remote(url.format('app.zip'),24*1024**2),meta)
    dependencies(user,project)
    print('服务、依赖和发布包检查通过：',meta['source'],flush=True)
    if check_only:
        return
    work=Path(tempfile.mkdtemp(prefix='stage-',dir=str(STATE)))
    dest=STATE/str(sequence)
    try:
        adds=stage(files,work)
        (work/'source').write_text(meta['source'])
        (work/'added.json').write_text(json.dumps(adds))
        (work/'previous.html').write_bytes(previous)
        work.rename(dest)
    finally:
        if work.exists():
            shutil.rmtree(str(work))
    print('备份位置：',dest,flush=True)
    activate(dest,files,meta)
    print('已通过本机后端、反向代理和前端校验：',meta['source'])

def unit_files():
    return {'quantforge-release.service':"""[Unit]
Description=Fetch approved QuantForge release
After=network-online.target quantforge.service
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -S /opt/.quantforge-releases/receiver.py sync
TimeoutStartSec=15min
PrivateTmp=yes
ProtectHome=yes
""",TIMER:"""[Unit]
Description=Check for approved QuantForge releases

[Timer]
OnBootSec=4min
OnUnitActiveSec=3min
AccuracySec=10s
Unit=quantforge-release.service

[Install]
WantedBy=timers.target
"""}

def install():
    require(Path(PYTHON).is_file(),'需要 /usr/bin/python3 (3.6+)')
    script=Path(__file__).read_bytes()
    paths={Path('/etc/systemd/system')/name:text.encode() for name,text in unit_files().items()}
    paths[AGENT]=script
    paths[STATE/'host']=TARGET.encode()
    for path,data in paths.items():
        require(not path.is_symlink() and (not path.exists() or path.read_bytes()==data),
                '存在不同配置，未覆盖 '+str(path))
    sync(check_only=True)
    for path,data in paths.items():
        atomic(path,data)
    cmd('systemctl','daemon-reload')
    cmd('systemctl','enable','--now',TIMER)
    cmd('systemctl','is-active',TIMER)
    print('发布定时器已启用。')
    sync()

def main():
    global TARGET
    require(os.geteuid()==0,'请使用 sudo。')
    os.umask(0o022)
    os.environ['PATH']='/usr/sbin:/usr/bin:/sbin:/bin'
    require(len(sys.argv)>=2 and sys.argv[1] in ('install','sync','rollback','check'),
            'install IP | check IP | sync | rollback')
    lock=open('/run/quantforge-release.lock','a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    require(not STATE.is_symlink(),'备份路径异常')
    STATE.mkdir(mode=0o700,exist_ok=True)
    require(STATE.stat().st_uid==0 and STATE.stat().st_mode & 0o077==0,'备份目录权限异常')
    action=sys.argv[1]
    if action in ('install','check'):
        require(len(sys.argv)==3,'需要指定站点 IPv4')
        TARGET=str(ipaddress.IPv4Address(sys.argv[2]))
        if action=='check':
            sync(check_only=True)
        else:
            install()
        return
    TARGET=(STATE/'host').read_text()
    if action=='rollback':
        work=STATE/str(highest())
        require((work/'complete').exists() and not (work/'rolled-back').exists(),'没有可回滚的版本')
        identity()
        require(json.loads((BASE/'web/dist/qf-release.json').read_text())['source']==(work/'source').read_text(),
                '站点版本已变化，请先核对')
        cmd('systemctl','disable','--now',TIMER)
        restore(work)
        print('已暂停自动发布并恢复原代码。')
    else:
        sync()

if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        sys.exit('发布程序未完成：'+str(exc))
