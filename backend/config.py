"""Startup bootstrap plus atomically persisted, validated dashboard settings."""
import json, os, tempfile, threading, logging
from pathlib import Path
from urllib.parse import urlsplit
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator, ConfigDict

ROOT=Path(__file__).resolve().parents[1]
load_dotenv(ROOT/'.env')
def path(value):
    p=Path(value).expanduser()
    return p if p.is_absolute() else ROOT/p
DATA=path(os.getenv('DATA_DIR','./data'))
MODELS=DATA/'models'
LIB=path(os.getenv('TINYASR_LIBRARY',str(ROOT/'engine'/'native'/('tinyasr.dll' if os.name=='nt' else 'libtinyasr.dylib' if __import__('sys').platform=='darwin' else 'libtinyasr.so'))))
DB=os.getenv('DATABASE_URL') or f'sqlite:///{DATA/"app.db"}'
KEY=os.getenv('APP_API_KEY','')
SETTINGS_PATH=DATA/'settings.json'
log=logging.getLogger('tinyasr.settings')
_lock=threading.RLock()

class RuntimeSettings(BaseModel):
    model_config=ConfigDict(extra='forbid', frozen=True)
    host:str=Field(default='127.0.0.1',max_length=80)
    port:int=Field(default=7860,ge=1024,le=65535)
    inference_threads:int=Field(default=2,ge=1,le=64)
    max_concurrent_sessions:int=Field(default=4,ge=1,le=64)
    max_session_seconds:int=Field(default=3600,ge=1,le=86400)
    max_upload_mb:int=Field(default=50,ge=1,le=500)
    max_file_seconds:int=Field(default=1800,ge=1,le=7200)
    save_transcripts:bool=True
    allowed_origins:tuple[str,...]=('http://localhost:5173','http://127.0.0.1:5173')
    @field_validator('host')
    @classmethod
    def valid_host(cls,v):
        import ipaddress
        v=v.strip()
        if v=='localhost': return v
        try: return str(ipaddress.ip_address(v))
        except ValueError: raise ValueError('Use localhost or an IP bind address')
    @field_validator('allowed_origins')
    @classmethod
    def valid_origins(cls,v):
        result=[]
        if len(v)>30: raise ValueError('At most 30 additional origins')
        for origin in v:
            origin=origin.strip().rstrip('/')
            parts=urlsplit(origin)
            if len(origin)>200 or parts.scheme not in ('https','http') or not parts.hostname or parts.username or parts.password or parts.path or parts.query or parts.fragment or '*' in origin:
                raise ValueError('Enter explicit HTTP(S) origins without paths or wildcards')
            try: _=parts.port
            except ValueError: raise ValueError('Invalid origin port')
            result.append(origin)
        return tuple(dict.fromkeys(result))

def _defaults():
    return RuntimeSettings(
        host=os.getenv('HOST','127.0.0.1'),port=int(os.getenv('PORT','7860')),
        inference_threads=int(os.getenv('INFERENCE_THREADS','2')),
        max_concurrent_sessions=int(os.getenv('MAX_CONCURRENT_SESSIONS','4')),
        max_session_seconds=int(os.getenv('MAX_SESSION_SECONDS','3600')),
        max_upload_mb=int(os.getenv('MAX_UPLOAD_MB','50')),
        max_file_seconds=int(os.getenv('MAX_FILE_SECONDS','1800')),
        save_transcripts=os.getenv('SAVE_TRANSCRIPTS','true').lower()=='true',
        allowed_origins=tuple(x.strip() for x in os.getenv('ALLOWED_ORIGINS','http://localhost:5173,http://127.0.0.1:5173').split(',') if x.strip()),
    )

def _load():
    baseline=_defaults()
    if not SETTINGS_PATH.exists(): return baseline
    try:
        stored=json.loads(SETTINGS_PATH.read_text(encoding='utf-8'))
        return RuntimeSettings.model_validate(baseline.model_dump()|stored)
    except (OSError,ValueError,TypeError) as e:
        # Do not overwrite a malformed config silently; operator can repair it.
        raise RuntimeError(f'Invalid dashboard settings at {SETTINGS_PATH}: {e}') from e

_current=_load()
STARTUP=_current
def runtime():
    return _current
def update_settings(settings:RuntimeSettings):
    global _current
    with _lock:
        DATA.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix='.settings-',dir=DATA)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                f.write(settings.model_dump_json(indent=2)); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,SETTINGS_PATH)
            _current=settings
        finally: Path(tmp).unlink(missing_ok=True)
        return _current

def public_settings():
    current=runtime()
    return dict(values=current.model_dump(),database_type='PostgreSQL' if DB.startswith(('postgresql','postgres:','postgres+')) else 'SQLite',data_dir=str(DATA),native_library=str(LIB),settings_file=str(SETTINGS_PATH),restart_required=(current.host,current.port)!=(STARTUP.host,STARTUP.port),active_host=STARTUP.host,active_port=STARTUP.port)
