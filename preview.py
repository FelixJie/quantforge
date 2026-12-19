"""Run the exact locally built candidate with isolated storage."""
import json, os, sys
from pathlib import Path
from receiver import unpack
root=Path(__file__).resolve().parent
meta=json.loads((root/'release.json').read_bytes())
files,project=unpack((root/'app.zip').read_bytes(),meta)
dest=root.parent/'qf-staging'/meta['sha256']
if not dest.exists():
    dest.mkdir(parents=True)
    for rel,data in files.items():
        p=dest/rel
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(data)
    (dest/'web/dist/assets/qf-preview.json').write_text(json.dumps(meta))
for rel,data in files.items():
    if (dest/rel).read_bytes()!=data:
        sys.exit('Staging files do not match the candidate. Check '+rel)
if any((d/'.env').exists() for d in [dest,*dest.parents]):
    sys.exit('Staging must run without .env files')
os.chdir(dest)
os.environ['QF_NO_BG']='1'
os.environ['PYTHONDONTWRITEBYTECODE']='1'
os.execv(sys.executable,[sys.executable,'-m','uvicorn','--app-dir','src','quantforge.api.app:app','--port','3000','--host','0.0.0.0','--no-access-log'])
