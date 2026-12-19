"""One-time setup. Never executes an application release as root."""
import ipaddress,os,sys,subprocess as sp,pwd,shutil,socket,time,zipfile,json,urllib.request as http
from pathlib import Path
root=Path('/opt/quantforge-staging')
state=root/'state'
unit=Path('/etc/systemd/system/quantforge-staging.service')
venv=Path('/opt/quantforge/.venv')
user='qfstage'
def command(*args):
    return sp.check_output(list(map(str,args)),timeout=90).decode().strip()
def check(cond,msg):
    if not cond:sys.exit(msg)
def service(host,client):
    return """[Unit]
Description=QuantForge isolated staging
After=network-online.target
Wants=network-online.target
[Service]
User=qfstage
Group=qfstage
WorkingDirectory=/opt/quantforge-staging/state
Environment=QF_NO_BG=1
Environment=HOME=/opt/quantforge-staging/state
Environment=OPENBLAS_NUM_THREADS=1
Environment=OMP_NUM_THREADS=1
ExecStart=/opt/quantforge/.venv/bin/python -I -S -B /opt/quantforge-staging/supervise.py /opt/quantforge/.venv %s %s 8088
Restart=on-failure
RestartSec=30
TimeoutStopSec=30
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths=/opt/quantforge-staging/state
InaccessiblePaths=-/opt/quantforge/data -/opt/quantforge/.env
MemoryMax=700M
CPUQuota=65%%
Nice=10
UMask=0077
[Install]
WantedBy=multi-user.target
"""%(client,host)
def main():
    os.umask(0o022)
    os.environ['PATH']='/usr/sbin:/usr/bin:/sbin:/bin'
    check(os.geteuid()==0,'Use sudo.')
    host=str(ipaddress.IPv4Address(sys.argv[1]))
    check(not root.is_symlink() and not unit.is_symlink(),'Unexpected symlink')
    installed=root.exists()
    if installed:
        check(root.stat().st_uid==0 and (root/'install.zip').is_file() and unit.is_file()
              and (root/'install.zip').read_bytes()==Path(sys.argv[0]).read_bytes(),'Staging already present. Check existing installation.')
        check(unit.read_text().startswith('[Unit]\nDescription=QuantForge isolated staging\n'),'Existing unit not recognized.')
    else:
        check(not unit.exists(),'Existing unit detected')
        with socket.socket() as sock:sock.bind(('0.0.0.0',8088))
        try: pwd.getpwnam(user)
        except KeyError:pass
        else:sys.exit('Existing qfstage account detected.')
    check((venv/'bin/python').is_file() and (venv/'lib').is_dir(),'Expected existing /opt/quantforge/.venv')
    check(not any((p/'.env').exists() for p in (root,root.parent,Path('/'))),'Unexpected .env in staging path.')
    check(shutil.disk_usage('/opt').free>350*1024**2,'Need 350 MiB free disk.')
    avail=int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemAvailable:')))
    check(installed or avail>=700*1024,'Less than 700 MiB available. Use a separate staging host.')
    check(int(command('systemctl','--version').split()[1])>=232,'Need systemd 232+')
    client=str(ipaddress.IPv4Address(input('Enter your computer public IPv4 (not server IP): ').strip()))
    check(ipaddress.ip_address(client).is_global and client!=host,'Use your computer public IPv4.')
    if not installed:
        command('useradd','--system','--user-group','--home-dir',state,'--no-create-home','--shell','/sbin/nologin',user)
    try:
        command('runuser','-u',user,'--',venv/'bin/python','-I','-S','-c','import sys;sys.exit(sys.version_info<(3,12))')
    except Exception:
        if not installed:command('userdel',user)
        sys.exit('Staging account cannot use Python 3.12+. Production permissions unchanged.')
    if not installed:
        root.mkdir(mode=0o755)
        state.mkdir(mode=0o700)
        account=pwd.getpwnam(user)
        os.chown(str(state),account.pw_uid,account.pw_gid)
        with zipfile.ZipFile(sys.argv[0]) as z:
            for name in ('supervise.py','prepare.py','server.py'):
                (root/name).write_bytes(z.read(name))
        (root/'install.zip').write_bytes(Path(sys.argv[0]).read_bytes())
    unit.write_text(service(host,client))
    command('systemctl','daemon-reload')
    command('systemctl','enable',unit.name)
    command('systemctl','restart',unit.name)
    for i in range(85):
        time.sleep(1)
        try:
            with http.build_opener(http.ProxyHandler({})).open('http://127.0.0.1:8088/api/system/health',timeout=2) as r:
                if json.load(r)['status']=='ok':
                    print('Staging ready locally: http://'+host+':8088/')
                    return
        except Exception:pass
    command('systemctl','stop',unit.name)
    sys.exit('Not ready. Inspect sudo journalctl -u quantforge-staging -n 30 --no-pager')
if __name__=='__main__':main()
