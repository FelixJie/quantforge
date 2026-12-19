"""Runs as an isolated service account. Only application data is updated."""
from pathlib import Path
import os,sys,subprocess,signal,time,json,urllib.request as http,hashlib,io,zipfile,tempfile,shutil
sys.path.insert(0,str(Path(__file__).parent))
from prepare import unpack
base=Path.cwd()
versions=base/'versions'
versions.mkdir(exist_ok=True)
(base/'data').mkdir(exist_ok=True)
bundle=Path(__file__).parent/'install.zip'
port=sys.argv[4]
url='http://127.0.0.1:'+port
def download(address,limit):
    with http.urlopen(address,timeout=15) as r:
        data=r.read(limit+1)
        if len(data)>limit: raise ValueError('too large')
        return data
def ready(folder):
    meta=json.loads((folder/'release.json').read_bytes())
    return (json.loads(download(url+'/api/system/health',4096))['status']=='ok'
        and json.loads(download(url+'/qf-release.json',4096))==meta
        and download(url+'/',1048576)==(folder/'web/dist/index.html').read_bytes())
def start(folder):
    proc=subprocess.Popen([sys.executable,'-I','-S','-B',str(bundle.parent/'server.py')]+sys.argv[1:],cwd=str(folder))
    for i in range(75):
        if proc.poll() is not None: break
        try:
            if ready(folder): return proc
        except Exception: pass
        time.sleep(1)
    stop(proc)
    raise RuntimeError('staging health failed')
def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try: proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
def stage(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as f:
        if f.getinfo('release.json').file_size>4096 or f.getinfo('app.zip').file_size>24*1024**2:raise ValueError('size')
        meta=f.read('release.json')
        digest=json.loads(meta)['sha256']
        tmp=Path(tempfile.mkdtemp(dir=str(versions)))
        try:
            unpack(tmp,f.read('app.zip'),meta)
            dest=versions/digest
            if not dest.exists(): tmp.rename(dest)
            return dest
        finally:
            if tmp.exists():shutil.rmtree(str(tmp))
def mark(path,content):
    tmp=base/(path+'.new')
    tmp.write_text(content)
    tmp.replace(base/path)
def fetch():
    head=json.loads(download('https://api.github.com/repos/FelixJie/quantforge/git/ref/heads/qf-staging',16384))['object']['sha']
    if len(head)!=40 or any(c not in '0123456789abcdef' for c in head): raise ValueError('ref')
    if (base/'seen').exists() and (base/'seen').read_text()==head:return None
    prefix='https://raw.githubusercontent.com/FelixJie/quantforge/'+head+'/'
    expected=download(prefix+'install.sha256',256).decode().split()[0]
    blob=download(prefix+'install.zip',25*1024**2)
    if hashlib.sha256(blob).hexdigest()!=expected:raise ValueError('checksum')
    return head,stage(blob)
def main():
    current=base/'current'
    active=versions/current.read_text() if current.exists() else stage(bundle.read_bytes())
    proc=start(active)
    mark('current',active.name)
    while True:
        try: proc.wait(timeout=180)
        except subprocess.TimeoutExpired: pass
        if proc.poll() is not None: raise SystemExit(1)
        try: result=fetch()
        except Exception as err:
            print('Cannot fetch staging update:',type(err).__name__,flush=True)
            continue
        if not result:continue
        head,new=result
        if new!=active:
            stop(proc)
            try: proc=start(new)
            except Exception:
                print('Restoring previous staging version',flush=True)
                proc=start(active)
            else:
                active=new
                mark('current',active.name)
        mark('seen',head)
if __name__=='__main__':main()
