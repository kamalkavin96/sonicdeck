"""Optional providers routed by DB registry. Only supported engines execute inference."""
from contextlib import contextmanager
from pathlib import Path
from importlib.util import find_spec
import subprocess,sys,shutil,threading,tempfile,re,logging,uuid,os
import numpy as np
from . import config as c
log=logging.getLogger('sonicdeck.providers')
# Standard HTTPS transfer works better behind corporate proxies; explicit operator env values win.
os.environ.setdefault('HF_HUB_DISABLE_XET','1')
os.environ.setdefault('HF_HUB_DOWNLOAD_TIMEOUT','120')
os.environ.setdefault('HF_HUB_ETAG_TIMEOUT','30')
def failure_hint(error):
    s=str(error).lower()
    if isinstance(error,ImportError):return 'Optional runtime dependency is missing or incompatible. Use Install / Repair runtime, restart, and retry.'
    if 'certificate' in s or 'ssl' in s or 'tls' in s:return 'TLS certificate verification failed. Configure the server’s trusted CA bundle (SSL_CERT_FILE / REQUESTS_CA_BUNDLE); do not disable certificate verification.'
    if '401' in s or '403' in s or 'gated' in s or 'repository not found' in s:return 'Repository not found, gated, or access denied. Check Hugging Face repository/revision and server credentials.'
    if 'no space' in s or 'disk full' in s:return 'Not enough free space for model files.'
    if 'timeout' in s or 'connect' in s or 'proxy' in s or 'network' in s:return 'Download connection failed. Check server network, proxy, DNS and Hugging Face access. Retry resumes the staging download.'
    if 'not supported' in s or 'compute type' in s:return 'Model/runtime is not compatible with CPU INT8 on this machine.'
    return 'Model operation failed. Confirm the repository is a converted CTranslate2 Whisper model; check backend logs for the detailed error.'
class Providers:
    def __init__(self,registry):
        self.registry=registry;self.root=c.DATA/'provider-models'/'whisper';self.lock=threading.RLock();self.loaded={};self.refs={};self.operations={};self.errors={}
        self.runtime_lock=threading.Lock();self.install_state={'state':'idle','message':''}
    def supported(self):
        return self.install_state['state'] not in ('installing','restart_required') and find_spec('faster_whisper') is not None
    def runtime(self):
        return dict(**self.install_state,available=self.supported(),python=sys.version.split()[0],virtualenv=sys.prefix!=sys.base_prefix)
    def install_runtime(self):
        with self.runtime_lock:
            if self.install_state['state']=='installing':raise ValueError('Runtime installation already in progress')
            if sys.prefix==sys.base_prefix:raise ValueError('Start SonicDeck with its .venv Python before installing optional runtime')
            if self.loaded or any(self.refs.values()) or self.operations:raise ValueError('Unload Whisper models and wait for operations before installing runtime')
            self.install_state={'state':'installing','message':'Installing optional faster-whisper and SOCKS proxy support in the server virtual environment…'}
            threading.Thread(target=self._install,daemon=True).start()
    def _install(self):
        # Never accept a user-supplied command, package name, index or shell script.
        try:
            command=[sys.executable,'-m','pip','install','--disable-pip-version-check','--no-input','--progress-bar','off','--only-binary=:all:','--upgrade-strategy','only-if-needed','faster-whisper>=1.1,<2','socksio>=1,<2']
            with tempfile.TemporaryFile(mode='w+') as output:
                proc=subprocess.run(command,stdout=output,stderr=subprocess.STDOUT,timeout=900)
                output.seek(0);tail=output.read()[-6000:]
            if proc.returncode:
                log.error('Optional runtime pip failed (exit %s)',proc.returncode)
                msg='No compatible binary wheels found. Use Python 3.12 in the project virtual environment, then retry.' if 'No matching distribution' in tail or 'Could not find a version' in tail else 'Runtime install failed. Verify PyPI access, proxy, trusted CA and virtual environment permissions.'
                self.install_state={'state':'failed','message':msg};return
            check=subprocess.run([sys.executable,'-c','from faster_whisper import WhisperModel; import ctranslate2; print(ctranslate2.__version__)'],capture_output=True,text=True,timeout=60)
            if check.returncode:raise RuntimeError('Installed runtime import failed')
            self.install_state={'state':'restart_required','message':'Runtime installed and import verified. Restart SonicDeck to use it safely.'}
        except Exception as e:
            log.exception('Runtime install failed')
            self.install_state={'state':'failed','message':'Runtime installation timed out or import verification failed. Check Python version, network and backend logs.'}
    def path(self,id):
        self.registry.model(id,'whisper')
        target=self.root/id
        if target.is_symlink() or self.root.is_symlink() or not target.resolve().is_relative_to(c.DATA.resolve()):raise ValueError('Unsafe provider model path')
        return target
    def installed(self,id):
        try:p=self.path(id);return all((p/f).is_file() for f in ('model.bin','config.json','tokenizer.json'))
        except ValueError:return False
    def list(self):
        out=[];pmap={p['id']:p for p in self.registry.view()['providers']}
        for m in self.registry.models('whisper'):
            id=m['id'];installed=self.installed(id)
            try:p=self.path(id)
            except ValueError: p=self.root/id; self.errors[id]='Unsafe model path; check local installation'
            try:size=sum(f.stat().st_size for f in p.iterdir() if f.is_file()) if installed else 0
            except OSError:size=0
            out.append(dict(id=id,name=m['name'],provider=pmap[m['provider']]['name'],repository=m['repository'],installed=installed,loaded=id in self.loaded,active=self.refs.get(id,0),disk_bytes=size,operation=self.operations.get(id),error=self.errors.get(id),runtime_available=self.supported(),mode='file+review',languages=m['languages'],language_status=m['language_status']))
        return out
    def discovery(self):
        pmap={p['id']:p for p in self.registry.view()['providers']}
        return [dict(id=m['id'],name=m['name'],provider=pmap[m['provider']]['name'],kind=m['kind'] or 'Custom',requirement=m['requirement'] or 'Separate runtime adapter',status='not_integrated') for m in self.registry.models('discovery')]
    def require(self):
        if not self.supported():raise ValueError('Install the optional faster-whisper runtime, then restart SonicDeck')
    def action(self,id,action):
        with self.lock:
            path=self.path(id);definition=self.registry.model(id,'whisper')
            if action in ('download','load'):self.require()
            self.operations[id]=action;self.errors.pop(id,None)
            try:
                if action=='download':
                    if self.installed(id):return
                    from faster_whisper.utils import download_model
                    self.root.mkdir(parents=True,exist_ok=True)
                    stage=self.root/('.partial-'+id)
                    if stage.is_symlink():raise ValueError('Unsafe staging directory')
                    expected=definition['repository']+'\n'+definition['revision']
                    marker=stage/'.sonicdeck-origin'
                    if stage.exists() and (not marker.is_file() or marker.read_text()!=expected):
                        stage.rename(self.root/('.incomplete-'+id+'-'+uuid.uuid4().hex[:8]))
                    stage.mkdir(exist_ok=True)
                    marker.write_text(expected)
                    # Incomplete legacy directories are preserved, not silently destroyed.
                    if path.exists():
                        path.rename(self.root/('.incomplete-'+id+'-'+uuid.uuid4().hex[:8]))
                    download_model(definition['repository'],output_dir=str(stage),revision=definition['revision'] or None)
                    if not all((stage/f).is_file() and (stage/f).stat().st_size>0 for f in ('model.bin','config.json','tokenizer.json')):raise ValueError('Incomplete download or incompatible model format (requires model.bin, config.json, tokenizer.json)')
                    # Record registration source before promotion; stage remains on error for retry.
                    (stage/'.sonicdeck-origin').write_text(definition['repository']+'\n'+definition['revision'])
                    stage.rename(path)
                elif action=='load':
                    if not self.installed(id):raise ValueError('Download the model before loading')
                    if id not in self.loaded:
                        from faster_whisper import WhisperModel
                        model=WhisperModel(str(path),device='cpu',compute_type='int8',cpu_threads=c.runtime().inference_threads,local_files_only=True)
                        self.registry.verify_languages(id,model.supported_languages)
                        self.loaded[id]=model
                elif action in ('unload','delete'):
                    if self.refs.get(id,0):raise ValueError('Model is in use')
                    self.loaded.pop(id,None)
                    if action=='delete' and path.exists():shutil.rmtree(path)
                    stage=self.root/('.partial-'+id)
                    if action=='delete' and stage.exists() and not stage.is_symlink():shutil.rmtree(stage)
                else:raise ValueError('Unknown provider operation')
            except ValueError as e:self.errors[id]=str(e);raise
            except Exception as e:
                log.exception('Provider operation failed for %s',id)
                self.errors[id]=failure_hint(e);raise ValueError(self.errors[id]) from e
            finally:self.operations.pop(id,None)
    @contextmanager
    def lease(self,id):
        with self.lock:
            self.action(id,'load');self.refs[id]=self.refs.get(id,0)+1;model=self.loaded[id]
        try:yield model
        finally:
            with self.lock:self.refs[id]-=1
    def transcribe(self,id,pcm,language,audio_profile="raw"):
        with self.lease(id) as model:
            audio=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768.0
            if language!='auto' and language not in model.supported_languages:raise ValueError('Language not supported by this Whisper model')
            segments,info=model.transcribe(audio,language=None if language=='auto' else language,beam_size=5 if audio_profile in ("music","noisy") else 4,word_timestamps=True,vad_filter=audio_profile!="music",condition_on_previous_text=audio_profile!="music")
            words=[]
            for segment in segments:
                if segment.words:
                    for w in segment.words:words.append(dict(text=w.word,start=float(w.start),end=float(w.end),join=not w.word.startswith(' ')))
                elif segment.text:words.append(dict(text=segment.text,start=float(segment.start),end=float(segment.end)))
            return info.language,float(info.language_probability),words

    @contextmanager
    def mixed_reviewer(self,id):
        """Explicitly selected, installed multilingual Whisper. Pin the lease for
        the entire live session. No network/model install from WebSocket."""
        if not self.installed(id):raise ValueError('Download the multilingual Whisper model in Models first')
        self.require()
        with self.lease(id) as model:
            import inspect
            if not {'en','ta'}.issubset(set(model.supported_languages)):
                raise ValueError('Choose a multilingual Whisper model supporting Tamil and English')
            if 'multilingual' not in inspect.signature(model.transcribe).parameters:
                raise ValueError('Update the faster-whisper runtime to a multilingual-capable version')
            def decode(pcm):
                audio=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768.0
                segments,_=model.transcribe(audio,language=None,task='transcribe',multilingual=True,
                    beam_size=5,word_timestamps=True,vad_filter=False,condition_on_previous_text=False,
                    temperature=0,compression_ratio_threshold=2.4,log_prob_threshold=-1.0,no_speech_threshold=.6)
                words=[]
                for segment in segments:
                    if segment.avg_logprob < -1.0 or segment.compression_ratio>2.4 or segment.no_speech_prob>.6:continue
                    for w in segment.words or []:
                        words.append(dict(text=w.word,start=float(w.start),end=float(w.end),probability=float(w.probability),join=not w.word.startswith(' ')))
                return words
            yield decode
