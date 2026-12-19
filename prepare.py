import hashlib, json, os, sys, zipfile
from pathlib import Path
def unpack(folder,archive,metadata):
    meta=json.loads(metadata)
    if hashlib.sha256(archive).hexdigest()!=meta['sha256']:
        raise ValueError('SHA256 mismatch')
    import io
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        if sum(f.file_size for f in z.infolist())>96*1024**2: raise ValueError('Oversized bundle')
        for name in z.namelist():
            if not name.startswith(('web/dist/','src/quantforge/','strategies/','config/','plugins/')): continue
            if any(not p or p.startswith('.') for p in name.split('/')) or '\\' in name: raise ValueError('Invalid path')
            f=folder/name
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_bytes(z.read(name))
    (folder/'release.json').write_bytes(metadata)
    (folder/'data').symlink_to('../../data',target_is_directory=True)
    if not (folder/'src/quantforge/api/app.py').exists() or not (folder/'web/dist/index.html').exists():raise ValueError('Missing application')
