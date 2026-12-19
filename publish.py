"""Build a public, runtime-only release from the verified GitHub master tip."""
import argparse, hashlib, io, json, os, re, subprocess as sp, tarfile, tempfile, zipfile
from pathlib import Path

REPO = 'FelixJie/quantforge'
BRANCH = 'refs/heads/qf-production'
HERE = Path(__file__).resolve().parent

def git(*args, data=None):
    return sp.check_output(['git',*args], input=data)

def remote(ref):
    result=git('ls-remote','origin',ref).split()
    return result[0].decode() if result else ''

def check(condition, reason):
    if not condition: raise SystemExit(reason)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def build(source,sequence):
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        tar=git('archive',source,'src/quantforge','config/default.yaml','config/macro_events.json',
                'strategies/examples','strategies/yaml','plugins/logger_plugin.py','pyproject.toml',
                'web/package.json','web/package-lock.json','web/src','web/public','web/index.html','web/vite.config.js')
        with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
            check(all(i.isfile() or i.isdir() for i in archive),'Unexpected archive entry')
            archive.extractall(path=root,filter='data')
        env={k:v for k,v in os.environ.items() if not k.startswith('VITE_')}
        for args in (['npm','ci','--no-audit','--no-fund'],['npm','run','build']):
            sp.run(args,cwd=root/'web',env=env,check=True)
        output=io.BytesIO()
        with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
            for sub in ['src/quantforge','web/dist','config','strategies','plugins','pyproject.toml']:
                target=root/sub
                for path in sorted(target.rglob('*')) if target.is_dir() else [target]:
                    check(not path.is_symlink(),'Symlink in release')
                    if not path.is_file(): continue
                    name=path.relative_to(root).as_posix()
                    check(not any(x.startswith('.') for x in Path(name).parts) and path.suffix in
                          {'.py','.yaml','.json','.svg','.js','.css','.html','.woff','.woff2','.ttf','.png','.toml'},
                          'Review unexpected file '+name)
                    blob=path.read_bytes()
                    check(not re.search(rb'-----BEGIN [A-Z ]*PRIVATE KEY-----|sk-[a-zA-Z0-9_-]{30,}',blob),
                          'Review potential private material in '+name)
                    zi=zipfile.ZipInfo(name)
                    zi.compress_type=zipfile.ZIP_DEFLATED
                    z.writestr(zi,blob)
        raw=output.getvalue()
        check(len(raw)<24*1024**2,'Release too large')
        (HERE/'app.zip').write_bytes(raw)
        manifest=dict(format=1,sequence=sequence,source=source,sha256=digest(raw))
        (HERE/'release.json').write_text(json.dumps(manifest,sort_keys=True,indent=2)+'\n')
        print(manifest)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=['build','push'])
    p.add_argument('--source',required=True,help='full master SHA for this release')
    p.add_argument('--approved-sha256',help='SHA-256 of the candidate approved after staging')
    args=p.parse_args()
    url=git('remote','get-url','origin').decode().strip()
    check(url.removesuffix('.git').lower()==('https://github.com/'+REPO).lower(),'Unexpected Git origin')
    source=args.source
    check(re.fullmatch('[0-9a-f]{40}',source) and remote('refs/heads/master')==source,'master mismatch')
    parent=remote(BRANCH)
    sequence=1
    if parent:
        git('fetch','--no-tags','origin',BRANCH)
        check(git('rev-parse','FETCH_HEAD').decode().strip()==parent,'Release branch changed')
        sequence=json.loads(git('show',parent+':release.json'))['sequence']+1
    if args.mode=='build':
        build(source,sequence)
        return
    release=json.loads((HERE/'release.json').read_bytes())
    check(args.approved_sha256==release['sha256'],'Confirm the exact candidate SHA-256 after staging approval')
    check(release['sequence']==sequence and release['source']==source and
          digest((HERE/'app.zip').read_bytes())==release['sha256'],'Stale release, build and verify again')
    entries=[]
    for name in ['README.md','app.zip','preview.py','publish.py','receiver.py','release.json']:
        data=(HERE/name).read_bytes()
        if parent and name in ['README.md','preview.py','publish.py','receiver.py']:
            check(data==git('show',parent+':'+name),'Review tooling changes separately: '+name)
        blob=git('hash-object','-w','--stdin',data=data).strip()
        entries.append(b'100644 blob '+blob+b'\t'+name.encode()+b'\n')
    tree=git('mktree',data=b''.join(entries)).decode().strip()
    identity=dict(os.environ)
    for k in ('AUTHOR','COMMITTER'):
        identity['GIT_'+k+'_NAME']='QuantForge Release'
        identity['GIT_'+k+'_EMAIL']='release@quantforge.invalid'
    commit=sp.check_output(['git','commit-tree',tree,*(['-p',parent] if parent else []),
                    '-m','Release master '+source],env=identity).decode().strip()
    check(remote(BRANCH)==parent and remote('refs/heads/master')==source,'Remote changed during packaging')
    sp.run(['git','push','origin',commit+':'+BRANCH],check=True)
    check(remote(BRANCH)==commit,'Remote verification failed')
    print('Release commit:',commit)

if __name__=='__main__':
    main()
