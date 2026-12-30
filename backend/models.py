"""Shared native model ownership; each package is downloaded and loaded only once."""
import gzip, shutil, threading, urllib.request, os, hashlib, ssl
from contextlib import contextmanager
from . import config as c
from .native import Native
from . import catalog as cat
# Existing install compatibility: known decompressed hashes are retained.
CHECKSUMS={
    'en-ru-uk.tzf':'78ab8bfdf294829dcc804ec9403283bb9ce4e69483ea59812c49ea5934b7ee69',
    'silero_vad.onnx':'f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31',
    'ta-te-kn-ml.tzf':'f00f25e36f8c93b2fa5dc013551082da6084efc23154eab9f60aaf35500659e4',
    'tinylid.bin':'fd4535843d26625a3267b5ca269e145007c62188da718672930bb409653e64bc',
}
MAX_UNCOMPRESSED=256*1024*1024
class Models:
    def __init__(self):
        self.lock=threading.RLock(); self.native=None; self.loaded={}; self.refs={}; self.lid=None; self.operations={}; self.actual_languages={}
    def engine(self):
        with self.lock:
            if self.native is None: self.native=Native(c.LIB)
            return self.native
    def file_exists(self,group): return (c.MODELS/cat.GROUPS[group]['file']).is_file()
    def group_for_language(self,lang):
        if lang=='auto':
            if 'auto' not in cat.GROUPS:raise ValueError('Restore the native language detector from the registry')
            return 'auto'
        gids=cat.LANGUAGE_GROUPS.get(lang)
        if not gids:raise ValueError("No registered native package for this language")
        # Prefer original/default package if installed. Otherwise use an installed alternative.
        return next((gid for gid in gids if self.file_exists(gid)),gids[0])
    def group(self,id):
        if id in cat.GROUPS: return id
        if id in cat.LANGUAGE_GROUPS: return self.group_for_language(id)
        raise ValueError('Unknown model package')
    def download_file(self,name,group):
        if name not in cat.FILES: raise ValueError('Unknown model file')
        c.MODELS.mkdir(parents=True,exist_ok=True); dest=c.MODELS/name
        if dest.is_file(): return dest
        gzpath=dest.with_name(dest.name+'.gz.part'); tmp=dest.with_name(dest.name+'.part'); meta=cat.FILES[name]
        try:
            digest=hashlib.sha256(); count=0
            with urllib.request.urlopen(f'https://huggingface.co/TelegramMessenger/TinyASR/resolve/{cat.REVISION}/models/'+name+'.gz',timeout=120,context=ssl.create_default_context()) as response, gzpath.open('wb') as out:
                while chunk:=response.read(1024*1024):
                    count+=len(chunk)
                    if count>meta['size']: raise RuntimeError('Unexpected compressed model size')
                    digest.update(chunk); out.write(chunk)
                    self.operations[group]={'action':'download','file':name,'received':count,'total':meta['size']}
            if count!=meta['size'] or digest.hexdigest()!=meta['sha256']: raise RuntimeError('Model checksum mismatch: '+name)
            total=0
            with gzip.open(gzpath,'rb') as z, tmp.open('wb') as out:
                while chunk:=z.read(1024*1024):
                    total+=len(chunk)
                    if total>MAX_UNCOMPRESSED: raise RuntimeError('Model exceeds extraction limit')
                    out.write(chunk)
            if name in CHECKSUMS:
                with tmp.open('rb') as f:
                    if hashlib.file_digest(f,'sha256').hexdigest()!=CHECKSUMS[name]: raise RuntimeError('Model checksum mismatch: '+name)
            os.replace(tmp,dest)
        finally:
            tmp.unlink(missing_ok=True); gzpath.unlink(missing_ok=True)
        return dest
    @contextmanager
    def operation(self,group,action):
        self.operations[group]={'action':action}
        try: yield
        finally: self.operations.pop(group,None)
    def _download(self,group):
        self.download_file(cat.GROUPS[group]['file'],group); self.download_file('silero_vad.onnx',group)
    def download(self,id):
        group=self.group(id)
        with self.lock,self.operation(group,'download'): self._download(group)
    def _load(self,group):
        if group=='auto':
            if self.lid is None:
                self._download(group); self.operations[group]={'action':'load'}
                self.lid=self.engine().lid(c.MODELS/'tinylid.bin',c.MODELS/'silero_vad.onnx',c.runtime().inference_threads)
            return self.lid
        if group not in self.loaded:
            self._download(group); self.operations[group]={'action':'load'}
            n=self.engine(); p=n.model(c.MODELS/cat.GROUPS[group]['file'],c.MODELS/'silero_vad.onnx',c.runtime().inference_threads)
            try:
                langs=[n.tinyasr_lang(p,i).decode() for i in range(n.tinyasr_lang_count(p))]
                if not langs: raise RuntimeError('Model has no supported languages')
                self.actual_languages[group]=langs; self.loaded[group]=p
            except BaseException: n.tinyasr_free(p); raise
        return self.loaded[group]
    def load(self,id):
        group=self.group(id)
        with self.lock,self.operation(group,'load'): return self._load(group)
    @contextmanager
    def lease_resolved(self,lang,model_id=None):
        with self.lock:
            group=self.group_for_language(lang) if model_id is None else model_id
            if group not in cat.GROUPS or (model_id is not None and lang not in cat.GROUPS[group]['languages']): raise ValueError('Model package does not support the requested language')
            with self.operation(group,'load'): p=self._load(group)
            self.refs[group]=self.refs.get(group,0)+1
        try: yield p,group
        finally:
            with self.lock: self.refs[group]-=1
    @contextmanager
    def lease(self,lang,model_id=None):
        with self.lease_resolved(lang,model_id) as (p,group):yield p
    def candidates(self):
        installed=list(dict.fromkeys(code for gid,g in cat.GROUPS.items() if self.file_exists(gid) for code in g['languages']))
        return installed or [code for code in ('en','ta') if code in cat.CATALOG] or list(cat.CATALOG)
    def model_languages(self,id):return list(cat.GROUPS[id]['languages'])
    def fallback_language(self,candidates=None):
        candidates=candidates or self.candidates()
        if not candidates: raise ValueError('No native speech models are registered')
        return 'en' if 'en' in candidates else candidates[0]
    def detect(self,pcm,candidates=None):
        with self.lease('auto') as p: return self.engine().detect(p,pcm,candidates or self.candidates())
    def unload(self,id,delete=False):
        group=self.group(id)
        with self.lock:
            if self.refs.get(group,0): raise ValueError('Model package is currently in use')
            if group=='auto' and self.lid: self.engine().tinylid_free(self.lid); self.lid=None
            elif group in self.loaded: self.engine().tinyasr_free(self.loaded.pop(group))
            if delete:
                (c.MODELS/cat.GROUPS[group]['file']).unlink(missing_ok=True); self.actual_languages.pop(group,None)
    def verify(self,id):
        group=self.group(id)
        with self.lock:
            if not self.file_exists(group): raise ValueError('Download the model before verifying')
            with self.operation(group,'verify'):
                self._download(group)
                n=self.engine()
                if group=='auto':
                    p=n.lid(c.MODELS/'tinylid.bin',c.MODELS/'silero_vad.onnx',c.runtime().inference_threads)
                    n.tinylid_free(p)
                else:
                    p=n.model(c.MODELS/cat.GROUPS[group]['file'],c.MODELS/'silero_vad.onnx',c.runtime().inference_threads)
                    try:
                        langs=[n.tinyasr_lang(p,i).decode() for i in range(n.tinyasr_lang_count(p))]
                        if not langs: raise RuntimeError('Model has no supported languages')
                        self.actual_languages[group]=langs
                    finally: n.tinyasr_free(p)
    def list(self):
        # Snapshot without blocking HTTP status on a long download.
        rows=[]
        for gid,g in cat.GROUPS.items():
            path=c.MODELS/g['file']
            try: size=path.stat().st_size; installed=True
            except FileNotFoundError: size=0; installed=False
            rows.append(dict(id=gid,name=g['name'],file=g['file'],languages=[{'id':k,'name':cat.LANGUAGE_NAMES[k]} for k in g['languages']],native_languages=self.actual_languages.get(gid,[]),installed=installed,loaded=(self.lid is not None if gid=='auto' else gid in self.loaded),active=self.refs.get(gid,0),download_bytes=cat.FILES[g['file']]['size'],disk_bytes=size,operation=self.operations.get(gid)))
        return rows
    def languages(self):
        return [{'id':code,'name':name,'installed':any(self.file_exists(g) for g in cat.LANGUAGE_GROUPS[code]),'loaded':any(g in self.loaded for g in cat.LANGUAGE_GROUPS[code])} for code,name in sorted(cat.LANGUAGE_NAMES.items(),key=lambda x:x[1])] + ([{'id':'auto','name':'Auto detect','installed':self.file_exists('auto'),'loaded':self.lid is not None}] if 'auto' in cat.GROUPS and cat.CATALOG else [])
    def close(self):
        for gid in cat.GROUPS: self.unload(gid)
