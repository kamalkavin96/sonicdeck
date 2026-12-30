import asyncio, hmac, json, logging, pathlib, shutil, subprocess, tempfile, time, uuid
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
import psutil
from fastapi import FastAPI, Depends, HTTPException, File, Form, UploadFile, WebSocket, WebSocketDisconnect, Security, Query
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from . import config as c
from .models import Models, CATALOG, GROUPS
from .store import Store, now
from .recognition import Stream, word_text, transcribe_file
log=logging.getLogger('tinyasr')
models=Models(); store=Store(c.DB); sessions={}
@asynccontextmanager
async def lifespan(app):
    if len(c.KEY)<24: raise RuntimeError('Set APP_API_KEY (at least 24 characters) in .env or environment')
    c.DATA.mkdir(parents=True,exist_ok=True); store.init(); yield
    models.close()
app=FastAPI(title='TinyASR Service',version='1.2.0',lifespan=lifespan)
header=APIKeyHeader(name='X-API-Key',auto_error=False)
def role(key):
    if not isinstance(key,str) or not key or len(key)>512: return None
    if hmac.compare_digest(key.encode(),c.KEY.encode()): return 'admin'
    return 'client' if store.valid(key) else None
def auth(key=Security(header)):
    r=role(key)
    if not r: raise HTTPException(401,'Invalid API key')
    return r
def admin(r=Depends(auth)):
    if r!='admin': raise HTTPException(403,'Admin key required')
def langcheck(lang):
    if not isinstance(lang,str) or lang not in (*CATALOG,'auto'): raise HTTPException(400,'Choose a supported language from /api/v1/languages')
    return lang
def modelcheck(lang,model_id):
    if model_id is not None and (not isinstance(model_id,str) or model_id not in GROUPS or lang not in GROUPS[model_id]['languages']): raise HTTPException(400,'Model package does not support the requested language; auto cannot be pinned')
    return model_id
def reserve(source,lang):
    if len(sessions)>=c.runtime().max_concurrent_sessions: raise HTTPException(429,'All inference slots are busy')
    id=str(uuid.uuid4()); sessions[id]=dict(id=id,source=source,language=lang,created=now(),seconds=0); return id
def result(id,lang,source,seconds,words,**extra): return dict(id=id,language=lang,source=source,seconds=round(seconds,3),words=words,text=word_text(words),**extra)
@app.get('/api/v1/health')
def health(): return dict(status='ok',native_installed=c.LIB.is_file())
@app.get('/api/v1/status',dependencies=[Depends(auth)])
async def status():
    ram=psutil.virtual_memory(); disk=shutil.disk_usage(c.DATA); cfg=c.runtime()
    return dict(cpu_percent=psutil.cpu_percent(),cpu_count=psutil.cpu_count(),ram_used=ram.used,ram_total=ram.total,disk_used=disk.used,disk_total=disk.total,active_sessions=len(sessions),capacity=cfg.max_concurrent_sessions,native_installed=c.LIB.is_file(),save_transcripts=cfg.save_transcripts,inference_threads=cfg.inference_threads,max_session_seconds=cfg.max_session_seconds,max_upload_mb=cfg.max_upload_mb,max_file_seconds=cfg.max_file_seconds)
@app.get('/api/v1/languages',dependencies=[Depends(auth)])
def languages(): return models.languages()
@app.get('/api/v1/models',dependencies=[Depends(auth)])
def list_models(): return models.list()
@app.post('/api/v1/models/{lang}/{action}',dependencies=[Depends(admin)])
def model_action(lang:str,action:str):
    if lang not in GROUPS and lang not in CATALOG: raise HTTPException(404,'Unknown model')
    try:
        if action=='download': models.download(lang)
        elif action=='load': models.load(lang)
        elif action=='unload': models.unload(lang)
        elif action=='delete': models.unload(lang,True)
        elif action=='verify': models.verify(lang)
        else: raise HTTPException(404,'Unknown action')
    except ValueError as e: raise HTTPException(409,str(e)) from e
    except HTTPException: raise
    except Exception as e: log.exception('Model operation failed'); raise HTTPException(503,'Model operation failed; check server logs and native installation') from e
    return models.list()
@app.get('/api/v1/sessions',dependencies=[Depends(admin)])
async def list_sessions(): return list(sessions.values())
@app.get('/api/v1/transcriptions',dependencies=[Depends(admin)])
def history(): return store.history()
@app.get('/api/v1/transcriptions/page',dependencies=[Depends(admin)])
def history_page(limit:int=Query(50,ge=1,le=100),cursor:str|None=Query(None,max_length=400),search:str=Query('',max_length=250),language:str=Query('',max_length=32),source:str=Query('',max_length=12)):
    if source not in ('','live','file'): raise HTTPException(400,'Invalid source filter')
    try: return store.history_page(limit,cursor,search.strip(),language,source)
    except ValueError as e: raise HTTPException(400,str(e)) from e
@app.get('/api/v1/settings',dependencies=[Depends(admin)])
def get_settings(): return c.public_settings()
@app.put('/api/v1/settings',dependencies=[Depends(admin)])
def save_settings(settings:c.RuntimeSettings):
    try: c.update_settings(settings)
    except OSError as e: log.exception('Settings write failed'); raise HTTPException(503,'Could not persist settings') from e
    return c.public_settings()
@app.get('/api/v1/transcriptions/{id}' ,dependencies=[Depends(admin)])
def get_history(id:str):
    item=store.get(id)
    if not item: raise HTTPException(404,'Not found')
    return item
@app.delete('/api/v1/transcriptions/{id}',dependencies=[Depends(admin)])
def delete_history(id:str):
    if not store.delete(id): raise HTTPException(404,'Not found')
    return {'deleted':True}
class KeyName(BaseModel): name:str=Field(min_length=1,max_length=80)
@app.get('/api/v1/keys',dependencies=[Depends(admin)])
def keys(): return store.keys()
@app.post('/api/v1/keys',dependencies=[Depends(admin)])
def create_key(body:KeyName): return store.create_key(body.name)
@app.delete('/api/v1/keys/{id}',dependencies=[Depends(admin)])
def revoke(id:str):
    if not store.revoke(id): raise HTTPException(404,'Not found')
    return {'deleted':True}

def convert(path,max_file=None):
    max_file=max_file if max_file is not None else c.runtime().max_file_seconds
    # Limit decoded audio even for compressed media. Decode one second beyond limit to detect overflow.
    p=subprocess.run(['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file,pipe','-format_whitelist','wav,mp3,mov,flac,ogg,matroska,webm,aac,amr,ac3,aiff,au,avi,mpeg,mpegts','-i',str(path),'-map','0:a:0','-t',str(max_file+1),'-ac','1','-ar','16000','-f','s16le','pipe:1'],capture_output=True,timeout=180)
    if p.returncode or not p.stdout: raise ValueError('Invalid or unsupported audio file')
    if len(p.stdout)>max_file*32000: raise ValueError('Audio duration limit exceeded')
    return p.stdout
@app.post('/api/v1/transcribe',dependencies=[Depends(auth)])
async def transcribe(file:UploadFile=File(...),language:str=Form('en'),model_id:str|None=Form(None)):
    langcheck(language); modelcheck(language,model_id); cfg=c.runtime(); id=reserve('file',language)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path=pathlib.Path(tmp)/'upload'; total=0
            with path.open('wb') as f:
                while chunk:=await file.read(1024*1024):
                    total+=len(chunk)
                    if total>cfg.max_upload_mb*1024**2: raise HTTPException(413,'Upload limit exceeded')
                    f.write(chunk)
            pcm=await run_in_threadpool(convert,path,cfg.max_file_seconds)
        lang,p,words=await run_in_threadpool(transcribe_file,models,pcm,language,model_id)
        item=result(id,lang,'file',len(pcm)/32000,words,confidence=p,fallback=(language=='auto' and p is None))
        await run_in_threadpool(store.record,item); return item
    except HTTPException: raise
    except ValueError as e: raise HTTPException(400,str(e)) from e
    except Exception as e: log.exception('File transcription failed'); raise HTTPException(503,'Transcription failed; check server logs') from e
    finally: sessions.pop(id,None); await file.close()
@app.websocket('/api/v1/ws/transcribe')
async def websocket(ws:WebSocket):
    origin=ws.headers.get('origin'); host=ws.headers.get('host'); cfg=c.runtime()
    if origin and origin not in cfg.allowed_origins and not (urlsplit(origin).scheme in ('http','https') and urlsplit(origin).netloc==host):
        await ws.close(code=1008); return
    await ws.accept(); stream=None; id=None
    try:
        start=await asyncio.wait_for(ws.receive_json(),10)
        if not isinstance(start,dict) or not await run_in_threadpool(role,ws.headers.get('x-api-key') or start.get('api_key')):
            await ws.send_json({'type':'error','message':'Invalid API key'}); await ws.close(1008); return
        lang=langcheck(start.get('language','en')); model_id=modelcheck(lang,start.get('model_id'))
        if start.get('type')!='start' or start.get('sample_rate',16000)!=16000 or start.get('channels',1)!=1 or start.get('encoding','pcm_s16le')!='pcm_s16le': raise ValueError('Expected start with mono 16 kHz PCM signed int16 little-endian')
        id=reserve('live',lang); stream=await run_in_threadpool(Stream,models,lang,model_id)
        await ws.send_json({'type':'ready','session_id':id,'language':lang}); deadline=time.monotonic()+cfg.max_session_seconds+30
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0: raise ValueError('Session duration limit exceeded')
            msg=await asyncio.wait_for(ws.receive(),min(30,remaining))
            if msg['type']=='websocket.disconnect': break
            if msg.get('bytes') is not None:
                pcm=msg['bytes']
                if len(pcm)>32000 or len(pcm)%2: raise ValueError('PCM frame must be even bytes and at most 32000 bytes')
                if stream.seconds+len(pcm)/32000>cfg.max_session_seconds: raise ValueError('Audio duration limit exceeded')
                events=await run_in_threadpool(stream.push,pcm); sessions[id].update(seconds=round(stream.seconds,2),language=stream.language)
            else:
                command=json.loads(msg.get('text') or '{}')
                if command.get('type')=='ping': await ws.send_json({'type':'pong'}); continue
                if command.get('type')!='stop': raise ValueError('Expected stop or ping')
                events=await run_in_threadpool(stream.finish)
                for event in events: await ws.send_json(event|{'session_id':id})
                item=result(id,stream.language,'live',stream.seconds,stream.words); await run_in_threadpool(store.record,item)
                await ws.send_json({'type':'completed',**item}); await ws.close(); break
            for event in events: await ws.send_json(event|{'session_id':id})
    except WebSocketDisconnect: pass
    except Exception as e:
        if not isinstance(e,(ValueError,HTTPException,TimeoutError)): log.exception('Streaming failed')
        try:
            await ws.send_json({'type':'error','message':e.detail if isinstance(e,HTTPException) else str(e) if isinstance(e,ValueError) else 'Session ended or inference failed; check server logs'})
            await ws.close(1008 if isinstance(e,(ValueError,HTTPException)) else 1011)
        except Exception: pass
    finally:
        if stream: await run_in_threadpool(stream.close)
        if id: sessions.pop(id,None)
DIST=c.ROOT/'frontend'/'dist'
if DIST.is_dir():
    app.mount('/assets',StaticFiles(directory=DIST/'assets'),name='assets')
    @app.get('/pcm-worklet.js',include_in_schema=False)
    def worklet(): return FileResponse(DIST/'pcm-worklet.js',media_type='application/javascript')
    @app.get('/',include_in_schema=False)
    def ui(): return FileResponse(DIST/'index.html')
else:
    @app.get('/',include_in_schema=False)
    def root(): return {'service':'TinyASR','docs':'/docs','ui':'Run frontend dev server or build frontend'}
