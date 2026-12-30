import asyncio, hmac, json, logging, pathlib, shutil, tempfile, time, uuid, threading
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
import psutil
from fastapi import FastAPI, Depends, HTTPException, File, Form, UploadFile, WebSocket, WebSocketDisconnect, Security, Query
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from . import config as c
from .models import Models
from . import catalog as cat
from .registry import Registry,ProviderDef,ModelDef
from .store import Store, now
from .providers import Providers
from .recognition import word_text, transcribe_file
from .live import RollingLive, ReviewSlots, RATE, WINDOW
from .audio import convert, PROFILES
log=logging.getLogger('tinyasr')
store=Store(c.DB);registry=Registry(store);models=Models();providers=Providers(registry);sessions={}; session_gate=threading.RLock()
@asynccontextmanager
async def lifespan(app):
    if len(c.KEY)<24: raise RuntimeError('Set APP_API_KEY (at least 24 characters) in .env or environment')
    c.DATA.mkdir(parents=True,exist_ok=True); store.init(); registry.init(); cat.configure(registry); app.state.review_slots=ReviewSlots(); yield
    models.close()
app=FastAPI(title='SonicDeck API',version='1.9.0',lifespan=lifespan)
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
    if not isinstance(lang,str) or (lang=='auto' and ('auto' not in cat.GROUPS or not cat.CATALOG)) or (lang!='auto' and lang not in cat.CATALOG): raise HTTPException(400,'Choose a supported language from /api/v1/languages')
    return lang
def modelcheck(lang,model_id):
    if model_id is not None and (not isinstance(model_id,str) or model_id not in cat.GROUPS or not cat.GROUPS[model_id]['languages'] or (lang!='auto' and lang not in cat.GROUPS[model_id]['languages'])): raise HTTPException(400,'Model package does not support the requested language')
    return model_id
def reserve(source,lang):
    if not session_gate.acquire(blocking=False):raise HTTPException(409,'Registry operation in progress; retry shortly')
    try:
        if len(sessions)>=c.runtime().max_concurrent_sessions: raise HTTPException(429,'All inference slots are busy')
        id=str(uuid.uuid4()); sessions[id]=dict(id=id,source=source,language=lang,created=now(),seconds=0); return id
    finally:session_gate.release()
def result(id,lang,source,seconds,words,**extra): return dict(id=id,language=lang,source=source,seconds=round(seconds,3),words=words,text=word_text(words),**extra)
@app.get('/api/v1/health')
def health(): return dict(status='ok',native_installed=c.LIB.is_file())
@app.get('/api/v1/status',dependencies=[Depends(auth)])
async def status():
    ram=psutil.virtual_memory(); disk=shutil.disk_usage(c.DATA); cfg=c.runtime()
    return dict(cpu_percent=psutil.cpu_percent(),cpu_count=psutil.cpu_count(),ram_used=ram.used,ram_total=ram.total,disk_used=disk.used,disk_total=disk.total,active_sessions=len(sessions),capacity=cfg.max_concurrent_sessions,native_installed=c.LIB.is_file(),save_transcripts=cfg.save_transcripts,inference_threads=cfg.inference_threads,max_session_seconds=cfg.max_session_seconds,max_upload_mb=cfg.max_upload_mb,max_file_seconds=cfg.max_file_seconds)
@app.get('/api/v1/dashboard',dependencies=[Depends(admin)])
async def dashboard():
    stats=await run_in_threadpool(store.dashboard)
    native=models.list(); external=providers.list(); packages=native+external
    stats['models']=dict(total=len(packages),native_total=len(native),external_total=len(external),downloaded=sum(x['installed'] for x in packages),loaded=sum(x['loaded'] for x in packages),available=sum(not x['installed'] for x in packages),disk_bytes=sum(x['disk_bytes'] for x in packages),operations=sum(bool(x['operation']) for x in packages))
    stats['sessions']=dict(active=len(sessions),live=sum(x['source']=='live' for x in sessions.values()),file=sum(x['source']=='file' for x in sessions.values()),capacity=c.runtime().max_concurrent_sessions)
    return stats
@app.get('/api/v1/registry',dependencies=[Depends(admin)])
def registry_get():return registry.view()
def registry_change(action):
    with session_gate:return _registry_change(action)
def _registry_change(action):
    # Do not mutate a catalog while a model lease or pending session can reference it.
    if sessions:raise HTTPException(409,'Finish active transcription sessions before editing the registry')
    if not models.lock.acquire(blocking=False):raise HTTPException(409,'Native model operation is in progress')
    try:
        if not providers.lock.acquire(blocking=False):raise HTTPException(409,'External model operation is in progress')
        try:
            if providers.install_state['state']=='installing':raise HTTPException(409,'Runtime installation in progress')
            if sessions:raise HTTPException(409,'Finish active transcription sessions before editing the registry')
            outcome=action();cat.configure(registry);return registry.view()|({'restore_result':outcome} if isinstance(outcome,dict) else {})
        except ValueError as e:raise HTTPException(409,str(e)) from e
        finally:providers.lock.release()
    finally:models.lock.release()
@app.post('/api/v1/registry/providers',dependencies=[Depends(admin)])
def registry_add_provider(body:ProviderDef):return registry_change(lambda:registry.add_provider(body))
def cache_matches(body):
    if not body.repository:return True
    path=providers.root/body.id;origin=path/'.sonicdeck-origin'
    return not path.exists() or (not path.is_symlink() and origin.is_file() and origin.read_text()==body.repository+'\n'+body.revision)
def unload_registration(id):
    definition=registry.model(id)
    if id in cat.GROUPS:
        if id in models.loaded or (id=='auto' and models.lid):models.unload(id)
    elif providers.installed(id):
        origin=providers.path(id)/'.sonicdeck-origin'
        if not origin.exists():origin.write_text(definition['repository']+'\n'+definition['revision'])
    if id in providers.loaded:providers.action(id,'unload')
@app.delete('/api/v1/registry/providers/{id}',dependencies=[Depends(admin)])
def registry_remove_provider(id:str,confirm:bool=Query(False)):
    if not confirm:raise HTTPException(400,'Confirm cascade deletion with confirm=true')
    def remove():
        for m in registry.models():
            if m['provider']==id:unload_registration(m['id'])
        registry.remove_provider(id)
    return registry_change(remove)
@app.post('/api/v1/registry/models',dependencies=[Depends(admin)])
def registry_add_model(body:ModelDef):
    def add():
        if not cache_matches(body):raise ValueError('Model ID has existing local files with unknown or different origin; choose a new ID or remove files first')
        registry.add_model(body)
    return registry_change(add)
@app.delete('/api/v1/registry/models/{id}',dependencies=[Depends(admin)])
def registry_remove_model(id:str,confirm:bool=Query(False)):
    if not confirm:raise HTTPException(400,'Confirm deletion with confirm=true')
    def remove():
        unload_registration(id);registry.remove_model(id)
    return registry_change(remove)
@app.get('/api/v1/registry/seed-options',dependencies=[Depends(admin)])
def registry_seed_options():return registry.seed_options()
class RestoreRequest(BaseModel):
    provider_id:str|None=None
    confirm:bool=False
@app.post('/api/v1/registry/restore',dependencies=[Depends(admin)])
def registry_restore(body:RestoreRequest):
    if not body.confirm:raise HTTPException(400,'Explicit confirmation required')
    return registry_change(lambda:registry.restore(body.provider_id,cache_matches))
@app.post('/api/v1/providers/whisper/runtime/install',dependencies=[Depends(admin)])
def install_whisper_runtime():
    try:
        with providers.lock:providers.install_runtime()
    except ValueError as e:raise HTTPException(409,str(e)) from e
    return providers.runtime()
@app.get('/api/v1/providers',dependencies=[Depends(auth)])
def provider_catalog():return dict(whisper=providers.list(),discovery=providers.discovery(),runtime=providers.runtime(),languages=registry.view()['languages'])
@app.post('/api/v1/providers/whisper/{id}/{action}',dependencies=[Depends(admin)])
def provider_action(id:str,action:str):
    try:providers.action(id,action)
    except ValueError as e:raise HTTPException(409,str(e)) from e
    except Exception as e:log.exception('Provider operation failed');raise HTTPException(503,'Provider operation failed; check server logs') from e
    return provider_catalog()
class SelectedIds(BaseModel):
    ids:list[str]=Field(min_length=1,max_length=500)
    def unique(self):
        if any(not id or len(id)>100 for id in self.ids):raise HTTPException(400,'Invalid transcript ID')
        return list(dict.fromkeys(self.ids))
@app.post('/api/v1/transcriptions/bulk/delete',dependencies=[Depends(admin)])
def bulk_delete(body:SelectedIds):return {'deleted':store.bulk_delete(body.unique())}
@app.post('/api/v1/transcriptions/bulk/export',dependencies=[Depends(admin)])
def bulk_export(body:SelectedIds,format:str=Query('json')):
    ids=body.unique()
    if format not in ('json','txt'):raise HTTPException(400,'Use json or txt')
    def stream():
        if format=='json':yield '['
        first=True
        for item in store.bulk_rows(ids):
            if format=='json':yield ('' if first else ',')+json.dumps(item,ensure_ascii=False)
            else:yield f"{item['created']} | {item['language']} | {item.get('provider_name') or 'Unknown provider'} | {item.get('model_name') or 'Unknown model'} | {item.get('model_artifact') or item.get('model_id') or 'Unknown package'} | {item['id']}\n{item['text']}\n\n"
            first=False
        if format=='json':yield ']'
    return StreamingResponse(stream(),media_type='application/json' if format=='json' else 'text/plain',headers={'Content-Disposition':f'attachment; filename="sonicdeck-history.{format}"'})
class KeyState(BaseModel):active:bool
@app.patch('/api/v1/keys/{id}',dependencies=[Depends(admin)])
def set_key_state(id:str,body:KeyState):
    if not store.set_key_active(id,body.active):raise HTTPException(404,'Not found')
    return {'active':body.active}
@app.get('/api/v1/languages',dependencies=[Depends(auth)])
def languages(): return models.languages()
@app.get('/api/v1/models',dependencies=[Depends(auth)])
def list_models(): return models.list()
@app.post('/api/v1/models/{lang}/{action}',dependencies=[Depends(admin)])
def model_action(lang:str,action:str):
    if lang not in cat.GROUPS and lang not in cat.CATALOG: raise HTTPException(404,'Unknown model')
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
def history_page(limit:int=Query(50,ge=1,le=100),cursor:str|None=Query(None,max_length=400),search:str=Query('',max_length=250),language:str=Query('',max_length=32),source:str=Query('',max_length=12),model_id:str=Query('',max_length=64)):
    if source not in ('','live','file'): raise HTTPException(400,'Invalid source filter')
    try: return store.history_page(limit,cursor,search.strip(),language,source,model_id)
    except ValueError as e: raise HTTPException(400,str(e)) from e
@app.get('/api/v1/settings',dependencies=[Depends(admin)])
def get_settings(): return c.public_settings()
@app.put('/api/v1/settings',dependencies=[Depends(admin)])
def save_settings(settings:c.RuntimeSettings):
    try: c.update_settings(settings)
    except OSError as e: log.exception('Settings write failed'); raise HTTPException(503,'Could not persist settings') from e
    return c.public_settings()
@app.get('/api/v1/transcriptions/{id}/chain',dependencies=[Depends(admin)])
def history_chain(id:str):
    items=store.chain(id)
    if not items:raise HTTPException(404,'Not found')
    return items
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

@app.get('/api/v1/audio/profiles',dependencies=[Depends(auth)])
def audio_profiles():return [dict(id=id,name=p['name'],description=p['description']) for id,p in PROFILES.items()]
@app.post('/api/v1/transcribe',dependencies=[Depends(auth)])
async def transcribe(file:UploadFile=File(...),language:str=Form('en'),model_id:str|None=Form(None),provider:str=Form('tinyasr'),audio_profile:str=Form('raw')):
    if audio_profile not in PROFILES:raise HTTPException(400,'Unknown audio processing profile')
    if provider=='tinyasr':langcheck(language);modelcheck(language,model_id)
    elif provider=='whisper':
        if not model_id or not providers.installed(model_id) or not providers.supported():raise HTTPException(409,'Download a Whisper model and install its optional runtime first')
        if not isinstance(language,str) or len(language)>16:raise HTTPException(400,'Invalid language')
    else:raise HTTPException(400,'Unknown provider')
    cfg=c.runtime(); id=reserve('file',language)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path=pathlib.Path(tmp)/'upload'; total=0
            with path.open('wb') as f:
                while chunk:=await file.read(1024*1024):
                    total+=len(chunk)
                    if total>cfg.max_upload_mb*1024**2: raise HTTPException(413,'Upload limit exceeded')
                    f.write(chunk)
            pcm=await run_in_threadpool(convert,path,cfg.max_file_seconds,audio_profile)
        if provider=='tinyasr':
            langcheck(language);modelcheck(language,model_id)
            lang,p,words,actual_model=await run_in_threadpool(transcribe_file,models,pcm,language,model_id,True)
        else:
            sessions[id].update(registry.provenance(model_id))
            lang,p,words=await run_in_threadpool(providers.transcribe,model_id,pcm,language,audio_profile);actual_model=model_id
        provenance=registry.provenance(actual_model)
        item=result(id,lang,'file',len(pcm)/32000,words,confidence=p,fallback=(language=='auto' and p is None),audio_profile=audio_profile,**provenance)
        await run_in_threadpool(store.record,item); return item
    except HTTPException: raise
    except ValueError as e: raise HTTPException(400,str(e)) from e
    except Exception as e: log.exception('File transcription failed'); raise HTTPException(503,'Transcription failed; check server logs') from e
    finally: sessions.pop(id,None); await file.close()
@app.websocket('/api/v1/ws/transcribe')
async def websocket(ws:WebSocket):
    origin=ws.headers.get('origin');host=ws.headers.get('host');cfg=c.runtime()
    if origin and origin not in cfg.allowed_origins and not (urlsplit(origin).scheme in ('http','https') and urlsplit(origin).netloc==host):
        await ws.close(code=1008);return
    await ws.accept();id=None;pipeline=None;review_lease=None;tasks=[];heartbeat=None;heartbeat_stop=asyncio.Event();connected=True;lock=asyncio.Lock()
    async def send(event):
        nonlocal connected
        if not connected:return
        async with lock:
            if not connected:return
            try:await asyncio.wait_for(ws.send_json(event|({'session_id':id} if id else {})),10)
            except Exception:connected=False
    async def report_progress():
        while not heartbeat_stop.is_set():
            await pipeline.progress()
            try:await asyncio.wait_for(heartbeat_stop.wait(),.5)
            except asyncio.TimeoutError:pass
    async def capture():
        nonlocal connected
        # Time limit controls recording, not the time required to finish queued audio.
        deadline=time.monotonic()+cfg.max_session_seconds+60
        try:
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0:return 'capture time limit'
                try:msg=await asyncio.wait_for(ws.receive(),min(60,remaining))
                except asyncio.TimeoutError:
                    if pipeline.spool.paused:continue
                    return 'audio intake timeout'
                if msg['type']=='websocket.disconnect':connected=False;return 'connection interrupted'
                if msg.get('bytes') is not None:
                    if pipeline.spool.paused:return 'PCM received while paused'
                    ok=pipeline.spool.append(msg['bytes'])
                    sessions[id].update(seconds=round(pipeline.spool.size/RATE,3),received_seconds=round(pipeline.spool.size/RATE,3))
                    if not ok:return 'audio duration limit'
                else:
                    command=json.loads(msg.get('text') or '{}')
                    if not isinstance(command,dict):return 'invalid command'
                    if command.get('type') in ('pause','resume'):
                        paused=command['type']=='pause'
                        pipeline.spool.paused=paused;pipeline.spool.changed.set()
                        sessions[id]['paused']=paused
                        await send({'type':'paused' if paused else 'resumed','received_seconds':round(pipeline.spool.size/RATE,3)})
                        continue
                    if command.get('type')=='ping':await send({'type':'pong'});continue
                    if command.get('type')=='stop':return 'stop' if not command.get('interrupted') else 'client reported interruption'
                    return 'expected stop, pause, resume or ping'
        except (WebSocketDisconnect,ConnectionError):connected=False;return 'connection interrupted'
        except asyncio.TimeoutError:return 'audio intake timeout'
        except (ValueError,OSError,RuntimeError) as e:
            log.warning('Audio intake stopped: %s',e);return 'audio intake error'
        finally:pipeline.spool.finish()
    try:
        start=await asyncio.wait_for(ws.receive_json(),10)
        if not isinstance(start,dict) or not await run_in_threadpool(role,ws.headers.get('x-api-key') or start.get('api_key')):
            await send({'type':'error','message':'Invalid API key'});await ws.close(1008);return
        if start.get('provider','tinyasr')!='tinyasr':raise ValueError('Live streaming supports TinyASR only')
        lang=langcheck(start.get('language','en'));model_id=modelcheck(lang,start.get('model_id'))
        if start.get('type')!='start' or start.get('sample_rate',16000)!=16000 or start.get('channels',1)!=1 or start.get('encoding','pcm_s16le')!='pcm_s16le':raise ValueError('Expected start with mono 16 kHz PCM signed int16 little-endian')
        protocol=start.get('protocol',1);review=start.get('review',True)
        if type(protocol) is not int or protocol not in (1,2) or type(review) is not bool:raise ValueError('Use protocol 1 or 2 and a boolean review option')
        parent=start.get('continuation_of')
        if parent is not None:
            if not isinstance(parent,str) or len(parent)>64 or await run_in_threadpool(role,ws.headers.get('x-api-key') or start.get('api_key'))!='admin':
                raise ValueError('Continuation requires a saved live transcript and admin key')
            old=await run_in_threadpool(store.get,parent)
            if not old or old['source']!='live':raise ValueError('Previous live transcript not found')
        id=reserve('live',lang);langcheck(lang);modelcheck(lang,model_id)
        review_id=start.get('review_model_id')
        reviewer=None;review_meta={}
        if review_id is not None:
            if not review or not isinstance(review_id,str) or not 1<=len(review_id)<=64:
                raise ValueError('Choose a valid correction model and enable background correction')
            prov=registry.provenance(review_id)
            if prov['provider']!='whisper':raise ValueError('Correction model must be a multilingual Whisper model')
            lease=providers.mixed_reviewer(review_id)
            reviewer=await asyncio.to_thread(lease.__enter__);review_lease=lease
            review_meta={f'review_{k}':v for k,v in prov.items()}
        pipeline=RollingLive(models,registry,lang,model_id,send,sessions[id],c.DATA,cfg.max_session_seconds,ws.app.state.review_slots,protocol,review,reviewer,review_meta)
        await pipeline.init()
        await send({'type':'ready','language':lang,'protocol':protocol,'review':review,'segment_seconds':WINDOW,**pipeline.meta})
        if not connected:return
        receiver=asyncio.create_task(capture());draft=asyncio.create_task(pipeline.draft())
        workers=[draft]
        if review:workers.append(asyncio.create_task(pipeline.review_audio()))
        tasks=[receiver,*workers];heartbeat=asyncio.create_task(report_progress())
        # A native decoder failure must stop intake immediately, while accepted PCM
        # is still available for the review reader. Never cancel an in-flight native call.
        done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        reason='stop'
        if receiver not in done:
            failed=any(t.done() and not t.cancelled() and t.exception() for t in workers)
            if failed:
                receiver.cancel()
                await asyncio.gather(receiver,return_exceptions=True)
                reason='decoder error'
            else:
                reason=await receiver
        else:reason=receiver.result()
        pipeline.spool.finish()
        results=await asyncio.gather(*workers,return_exceptions=True)
        errors=[e for e in results if isinstance(e,BaseException)]
        for e in errors:log.error('Live worker failed: %s',e)
        if errors:reason='decoder error'
        await pipeline.reconcile()
        heartbeat_stop.set();await heartbeat
        await pipeline.progress(True)
        info=pipeline.progress_data();complete=reason=='stop' and pipeline.processed==pipeline.spool.size and not errors
        if not pipeline.resolved_model_id:raise ValueError('No speech model could be resolved')
        item=result(id,pipeline.language,'live',pipeline.spool.size/RATE,pipeline.words(),audio_profile='live',continuation_of=parent,**pipeline.meta,
                    confidence=pipeline.confidence,fallback=pipeline.fallback,capture_complete=complete,finish_reason=reason,**info)
        # Preserve accepted audio's transcript on disconnect; do not create empty
        # history rows for connection-only probes.
        if pipeline.spool.size or reason=='stop':await run_in_threadpool(store.record,item)
        await send({'type':'completed',**item})
        if connected:await ws.close()
    except WebSocketDisconnect:pass
    except Exception as e:
        if not isinstance(e,(ValueError,HTTPException,TimeoutError)):log.exception('Streaming failed')
        await send({'type':'error','message':e.detail if isinstance(e,HTTPException) else str(e) if isinstance(e,ValueError) else 'Session ended or inference failed; check server logs'})
        if connected:
            try:await ws.close(1008 if isinstance(e,(ValueError,HTTPException)) else 1011)
            except Exception:pass
    finally:
        heartbeat_stop.set()
        if heartbeat:await asyncio.gather(heartbeat,return_exceptions=True)
        if pipeline:
            pipeline.spool.finish()
            # Wait for native calls before releasing their model lease or deleting spool.
            if tasks:
                if not tasks[0].done():tasks[0].cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
            await pipeline.close()
        if review_lease:await asyncio.to_thread(review_lease.__exit__,None,None,None)
        if id:sessions.pop(id,None)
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
