"""ctypes binding for TinyASR C ABI v10. All returned JSON strings are copied immediately."""
import ctypes as C
import json
import numpy as np
P, S, U, I, Z, F = C.c_void_p, C.c_char_p, C.c_uint32, C.c_int, C.c_size_t, C.c_float
FP = C.POINTER(F)

def floats(pcm: bytes):
    if len(pcm) % 2: raise ValueError('PCM frames must contain whole int16 samples')
    return np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768.0

def decode(value):
    return json.loads(value.decode('utf-8')) if value else []

class Native:
    def __init__(self, path):
        self.lib = C.CDLL(str(path))
        def bind(name, result, *args):
            fn = getattr(self.lib, name); fn.restype = result; fn.argtypes = list(args); setattr(self, name, fn)
        bind('tinyasr_version', U)
        if self.tinyasr_version() != 10: raise RuntimeError('TinyASR ABI 10 required; run scripts/build_native.py')
        bind('tinyasr_load_file', P, S,S,P,Z)
        bind('tinyasr_free', None,P)
        bind('tinyasr_set_threads',None,P,U)
        bind('tinyasr_lang_count',U,P)
        bind('tinyasr_lang',S,P,U)
        bind('tinyasr_session_new',P,P,S,P,U,I,P,Z)
        bind('tinyasr_session_push',S,P,FP,Z)
        bind('tinyasr_session_finish',S,P)
        bind('tinyasr_session_free',None,P)
        bind('tinyasr_file_new',P,P,S,U,P,Z)
        bind('tinyasr_file_push',None,P,FP,Z)
        bind('tinyasr_file_next',S,P)
        bind('tinyasr_file_finish',None,P)
        bind('tinyasr_file_free',None,P)
        bind('tinylid_load',P,P,Z)
        bind('tinylid_free',None,P)
        bind('tinylid_set_vad',I,P,P,Z)
        bind('tinylid_set_threads',None,P,U)
        bind('tinylid_detect',I,P,FP,Z,S,P,Z,C.POINTER(F))
    def model(self, asr, vad, threads):
        err=C.create_string_buffer(512)
        p=self.tinyasr_load_file(str(asr).encode('utf-8'),str(vad).encode('utf-8'),err,len(err))
        if not p: raise RuntimeError(err.value.decode(errors='replace'))
        self.tinyasr_set_threads(p,threads)
        return p
    def session(self, model, language, beam=4,low_cpu=False): return Recognition(self,model,language,beam,False,low_cpu)
    def file(self, model, language, beam=4): return Recognition(self,model,language,beam,True)
    def lid(self,path,vad,threads):
        raw=path.read_bytes(); p=self.tinylid_load(raw,len(raw))
        if not p: raise RuntimeError('Invalid TinyLID model')
        raw=vad.read_bytes()
        if self.tinylid_set_vad(p,raw,len(raw)) != 0:
            self.tinylid_free(p); raise RuntimeError('Invalid VAD model')
        self.tinylid_set_threads(p,threads); return p
    def detect(self,p,pcm,candidates=('en','ta')):
        x=floats(pcm); lang=C.create_string_buffer(32); prob=F()
        rc=self.tinylid_detect(p,x.ctypes.data_as(FP),len(x),','.join(candidates).encode('utf-8'),lang,len(lang),C.byref(prob))
        if rc<0: raise RuntimeError('TinyLID detection failed')
        return (lang.value.decode(),float(prob.value)) if rc==1 else (None,None)

class Recognition:
    def __init__(self,n,m,lang,beam,file,low_cpu=False):
        self.n=n; self.file=file; err=C.create_string_buffer(512)
        self.p=(n.tinyasr_file_new(m,lang.encode(),beam,err,len(err)) if file else n.tinyasr_session_new(m,lang.encode(),None,beam,int(low_cpu),err,len(err)))
        if not self.p: raise RuntimeError(err.value.decode(errors='replace'))
    def drain(self):
        words=[]
        while True:
            raw=self.n.tinyasr_file_next(self.p)
            if raw is None: return words
            words.extend(decode(raw))
    def push(self,pcm):
        x=floats(pcm); ptr=x.ctypes.data_as(FP)
        if self.file:
            self.n.tinyasr_file_push(self.p,ptr,len(x)); return self.drain()
        return decode(self.n.tinyasr_session_push(self.p,ptr,len(x)))
    def finish(self):
        if self.file:
            self.n.tinyasr_file_finish(self.p); return self.drain()
        return decode(self.n.tinyasr_session_finish(self.p))
    def close(self):
        if self.p:
            (self.n.tinyasr_file_free if self.file else self.n.tinyasr_session_free)(self.p); self.p=None
