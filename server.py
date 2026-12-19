import os,sys,ipaddress
from pathlib import Path
root=Path.cwd()
lib=Path(sys.argv[1])/'lib'/('python%d.%d'%sys.version_info[:2])/'site-packages'
sys.path[:0]=[str(root/'src'),str(root),str(lib)]
os.environ['QF_NO_BG']='1'
if any((d/'.env').exists() for d in [root,*root.parents]):
    sys.exit("Unexpected .env file in staging path")
import uvicorn
from quantforge.api.app import app
from starlette.responses import PlainTextResponse,FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
allowed=ipaddress.IPv4Address(sys.argv[2])
app.add_middleware(TrustedHostMiddleware,allowed_hosts=[sys.argv[3],'127.0.0.1','localhost'])
@app.middleware('http')
async def stage(req,call_next):
    if req.url.path=='/qf-release.json':
        return FileResponse('release.json',headers={'Cache-Control':'no-store'})
    if req.method=='HEAD' and req.url.path=='/':
        req.scope['method']='GET'
    response=await call_next(req)
    response.headers['X-Robots-Tag']='noindex, nofollow'
    return response
async def gateway(scope,receive,send):
    if scope['type'] in ('http','websocket') and scope['client'][0] not in ('127.0.0.1',str(allowed)):
        if scope['type']=='websocket':
            return await send({'type':'websocket.close','code':1008})
        return await PlainTextResponse('Staging access restricted',403)(scope,receive,send)
    await app(scope,receive,send)
uvicorn.run(gateway,host='0.0.0.0',port=int(sys.argv[4]),proxy_headers=False,access_log=False)
