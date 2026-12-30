"""Normalized database registry; seed JSON is only read on initial import or explicit restore."""
import json, re, threading, sqlite3, os, tempfile
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator
from . import config as c
SLUG=r'^[a-z0-9][a-z0-9_-]{0,63}$'
REPO=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$'
class ProviderDef(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str=Field(pattern=SLUG)
    name:str=Field(min_length=1,max_length=100)
    adapter:Literal['whisper','tinyasr','discovery']
class ModelDef(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str=Field(pattern=SLUG)
    provider:str=Field(pattern=SLUG)
    name:str=Field(min_length=1,max_length=160)
    repository:str=Field(default='',max_length=200)
    revision:str=Field(default='',max_length=100)
    kind:str=Field(default='',max_length=100)
    requirement:str=Field(default='',max_length=200)
    languages:list[str]=Field(default_factory=list,max_length=150)
    @field_validator('repository')
    @classmethod
    def repo(cls,v):
        if v and (not re.fullmatch(REPO,v) or '..' in v or v.endswith(('.', '-'))):raise ValueError('Use a Hugging Face owner/repository identifier, not a URL')
        return v
    @field_validator('revision')
    @classmethod
    def rev(cls,v):
        if v and (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}',v) or '..' in v):raise ValueError('Invalid revision')
        return v
    @field_validator('languages')
    @classmethod
    def lang(cls,v):
        if any(not re.fullmatch(r'[a-z]{2,3}(?:-[a-z0-9]{2,8})?',x) for x in v):raise ValueError('Invalid language code')
        return list(dict.fromkeys(v))
class Registry:
    def __init__(self,store,seed_dir=None):
        self.store=store;self.seed_dir=Path(seed_dir or c.ROOT/'registry');self.lock=threading.RLock()
        self._providers={};self._models={};self.artifacts={};self._languages={}
    def _seed(self):
        p=[ProviderDef.model_validate(x) for x in json.loads((self.seed_dir/'providers.json').read_text())]
        m=[ModelDef.model_validate(x) for file in sorted((self.seed_dir/'models').glob('*.json')) for x in json.loads(file.read_text())]
        a=json.loads((self.seed_dir/'native-artifacts.json').read_text())
        langfile=self.seed_dir/'languages.json'
        names=json.loads(langfile.read_text()) if langfile.is_file() else a['language_names']
        return p,m,a,names
    def _schema(self,db):
        q=self.store.sql
        q(db,'CREATE TABLE IF NOT EXISTS registry_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        q(db,"CREATE TABLE IF NOT EXISTS providers (id TEXT PRIMARY KEY,name TEXT NOT NULL,adapter TEXT NOT NULL CHECK(adapter IN ('tinyasr','whisper','discovery')))")
        q(db,'CREATE TABLE IF NOT EXISTS languages (code TEXT PRIMARY KEY,name TEXT NOT NULL)')
        q(db,'CREATE TABLE IF NOT EXISTS native_files (filename TEXT PRIMARY KEY,sha256 TEXT NOT NULL,size_bytes BIGINT NOT NULL CHECK(size_bytes>=0))')
        q(db,'CREATE TABLE IF NOT EXISTS native_artifacts (id TEXT PRIMARY KEY,name TEXT NOT NULL,filename TEXT NOT NULL REFERENCES native_files(filename))')
        q(db,'CREATE TABLE IF NOT EXISTS native_artifact_languages (artifact_id TEXT REFERENCES native_artifacts(id) ON DELETE CASCADE,language_code TEXT REFERENCES languages(code),PRIMARY KEY(artifact_id,language_code))')
        q(db,"CREATE TABLE IF NOT EXISTS models (id TEXT PRIMARY KEY,provider_id TEXT NOT NULL REFERENCES providers(id) ON DELETE CASCADE,name TEXT NOT NULL,repository TEXT NOT NULL DEFAULT '',revision TEXT NOT NULL DEFAULT '',kind TEXT NOT NULL DEFAULT '',requirement TEXT NOT NULL DEFAULT '',native_artifact_id TEXT REFERENCES native_artifacts(id),language_status TEXT NOT NULL DEFAULT 'unknown' CHECK(language_status IN ('unknown','declared','verified')))")
        q(db,'CREATE INDEX IF NOT EXISTS idx_models_provider ON models(provider_id)')
        q(db,'CREATE TABLE IF NOT EXISTS model_languages (model_id TEXT REFERENCES models(id) ON DELETE CASCADE,language_code TEXT REFERENCES languages(code),PRIMARY KEY(model_id,language_code))')
        q(db,'CREATE INDEX IF NOT EXISTS idx_model_languages_code ON model_languages(language_code)')
    def _insert_artifacts(self,db,a,names):
        q=self.store.sql
        for code,name in {**names,**a['language_names']}.items():q(db,'INSERT INTO languages VALUES (?,?) ON CONFLICT(code) DO NOTHING',(code,name))
        q(db,"INSERT INTO registry_meta VALUES ('native_revision',?) ON CONFLICT(key) DO NOTHING",(a['revision'],))
        for file,v in a['files'].items():q(db,'INSERT INTO native_files VALUES (?,?,?) ON CONFLICT(filename) DO NOTHING',(file,v['sha256'],v['size']))
        for id,g in a['groups'].items():
            q(db,'INSERT INTO native_artifacts VALUES (?,?,?) ON CONFLICT(id) DO NOTHING',(id,g['name'],g['file']))
            for code in g['languages']:q(db,'INSERT INTO native_artifact_languages VALUES (?,?) ON CONFLICT DO NOTHING',(id,code))
    def _insert_provider(self,db,p):
        return self.store.sql(db,'INSERT INTO providers VALUES (?,?,?) ON CONFLICT(id) DO NOTHING',(p.id,p.name,p.adapter)).rowcount
    def _insert_model(self,db,m):
        q=self.store.sql
        p=q(db,'SELECT adapter FROM providers WHERE id=?',(m.provider,)).fetchone()
        if not p:raise ValueError('Unknown provider')
        a=m.id if p['adapter']=='tinyasr' else None
        if a and not q(db,'SELECT id FROM native_artifacts WHERE id=?',(a,)).fetchone():raise ValueError('Choose an official native artifact ID')
        if p['adapter']=='whisper' and not m.repository:raise ValueError('A compatible CTranslate2 Whisper Hugging Face repository is required')
        codes=[r['language_code'] for r in q(db,'SELECT language_code FROM native_artifact_languages WHERE artifact_id=?',(a,))] if a else m.languages
        count=q(db,'INSERT INTO models VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING',(m.id,m.provider,m.name,m.repository,m.revision,m.kind,m.requirement,a,'declared' if codes or a else 'unknown')).rowcount
        if count:
            for code in codes:
                q(db,'INSERT INTO languages VALUES (?,?) ON CONFLICT(code) DO NOTHING',(code,code.upper()))
                q(db,'INSERT INTO model_languages VALUES (?,?) ON CONFLICT DO NOTHING',(m.id,code))
        return count
    def _backup_legacy_sqlite(self):
        if self.store.pg:return
        # SQLite backup API includes committed WAL data, unlike copying the DB file.
        with self.store.conn() as db:
            has=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='registry_models'").fetchone()
            if not has:return
            folder=self.store.path.parent/'.backups';folder.mkdir(mode=0o700,exist_ok=True)
            fd,name=tempfile.mkstemp(prefix='registry-v1.4-',suffix='.db',dir=folder);os.close(fd)
            try:
                target=sqlite3.connect(name)
                try:db.backup(target)
                finally:target.close()
            except BaseException:Path(name).unlink(missing_ok=True);raise
    def init(self):
        self._backup_legacy_sqlite()
        with self.lock,self.store.conn() as db:
            if not self.store.pg:db.execute('BEGIN IMMEDIATE')
            self._schema(db);q=self.store.sql
            claim=q(db,"INSERT INTO registry_meta VALUES ('schema_version','2') ON CONFLICT(key) DO NOTHING").rowcount
            if claim:
                old=q(db,"SELECT value FROM registry_meta WHERE key='native_artifacts'").fetchone()
                if old:
                    # v1.4 migration: preserve current custom records and omissions; don't reseed defaults.
                    a=json.loads(old['value']);p=[ProviderDef.model_validate_json(r['definition']) for r in q(db,'SELECT definition FROM registry_providers')]
                    m=[ModelDef.model_validate_json(r['definition']) for r in q(db,'SELECT definition FROM registry_models')]
                    # The old schema had no external language declaration. Unknown is honest until load verifies it.
                    names=a['language_names']
                    # Migrate declared language metadata for matching defaults, without restoring removed models.
                    if (self.seed_dir/'languages.json').is_file():
                        _,defaults,_,seed_names=self._seed();names={**seed_names,**names}
                        by_id={x.id:x for x in defaults}
                        for item in m:
                            seed=by_id.get(item.id)
                            if seed and item.provider==seed.provider and item.repository==seed.repository:item.languages=seed.languages
                else:p,m,a,names=self._seed()
                self._insert_artifacts(db,a,names)
                for item in p:self._insert_provider(db,item)
                for item in m:self._insert_model(db,item)
                if old:
                    q(db,'DROP TABLE registry_models');q(db,'DROP TABLE registry_providers')
                    q(db,"DELETE FROM registry_meta WHERE key='native_artifacts'")
                q(db,"INSERT INTO registry_meta VALUES ('seed_version','1') ON CONFLICT(key) DO NOTHING")
        self.reload()
    def reload(self):
        with self.lock,self.store.conn() as db:
            q=self.store.sql
            p={r['id']:dict(r) for r in q(db,'SELECT * FROM providers ORDER BY id')}
            names={r['code']:r['name'] for r in q(db,'SELECT * FROM languages ORDER BY name')}
            m={}
            for r in q(db,'SELECT * FROM models ORDER BY id'):
                d=dict(r);d['provider']=d.pop('provider_id');d['languages']=[];m[d['id']]=d
            for r in q(db,'SELECT * FROM model_languages ORDER BY language_code'):
                if r['model_id'] in m:m[r['model_id']]['languages'].append(r['language_code'])
            a={'revision':q(db,"SELECT value FROM registry_meta WHERE key='native_revision'").fetchone()['value'],'files':{r['filename']:dict(size=r['size_bytes'],sha256=r['sha256']) for r in q(db,'SELECT * FROM native_files')},'language_names':names,'groups':{r['id']:dict(name=r['name'],file=r['filename'],languages=[]) for r in q(db,'SELECT * FROM native_artifacts ORDER BY id')}}
            for r in q(db,'SELECT * FROM native_artifact_languages ORDER BY language_code'):a['groups'][r['artifact_id']]['languages'].append(r['language_code'])
            self._providers=p;self._models=m;self.artifacts=a;self._languages=names
    def model(self,id,adapter=None):
        m=self._models.get(id)
        if not m or (adapter and self._providers.get(m['provider'],{}).get('adapter')!=adapter):raise ValueError('Model is not registered for this engine')
        return m
    def models(self,adapter=None):
        p=self._providers
        return [m for m in self._models.values() if not adapter or p.get(m['provider'],{}).get('adapter')==adapter]
    def provenance(self,id):
        m=self.model(id);p=self._providers[m['provider']]
        return dict(provider=p['adapter'],provider_id=p['id'],provider_name=p['name'],model_id=m['id'],model_name=m['name'],model_artifact=self.artifacts['groups'][id]['file'] if p['adapter']=='tinyasr' else m['repository'],model_revision=self.artifacts['revision'] if p['adapter']=='tinyasr' else m['revision'] or None)
    def view(self):
        # Seed is not read by regular startup/listing. Missing providers can be restored by known ID through the UI.
        return dict(providers=list(self._providers.values()),models=self.models(),languages=[dict(code=k,name=v) for k,v in self._languages.items()],native_artifacts=[dict(id=i,name=g['name'],file=g['file'],languages=g['languages']) for i,g in self.artifacts['groups'].items()],seed_version=1,schema_version=2)
    def seed_options(self):
        p,m,_,_=self._seed()
        return dict(providers=[dict(id=x.id,name=x.name,models=sum(y.provider==x.id for y in m)) for x in p])
    def add_provider(self,p):
        with self.lock,self.store.conn() as db:
            if p.adapter=='tinyasr' and p.id!='tinyasr':raise ValueError('Native adapter provider ID must be tinyasr')
            if not self._insert_provider(db,p):raise ValueError('Provider ID already exists')
        self.reload()
    def add_model(self,m):
        with self.lock,self.store.conn() as db:
            if not self._insert_model(db,m):raise ValueError('Model ID already exists')
        self.reload()
    def remove_model(self,id):
        with self.lock,self.store.conn() as db:
            if not self.store.sql(db,'DELETE FROM models WHERE id=?',(id,)).rowcount:raise ValueError('Unknown model')
        self.reload()
    def remove_provider(self,id):
        with self.lock,self.store.conn() as db:
            if not self.store.sql(db,'DELETE FROM providers WHERE id=?',(id,)).rowcount:raise ValueError('Unknown provider')
        self.reload()
    def restore(self,provider_id=None,allow_model=None):
        p,m,a,names=self._seed()
        if provider_id and not any(x.id==provider_id for x in p):raise ValueError('Unknown default provider')
        added_p=added_m=skipped=0
        with self.lock,self.store.conn() as db:
            for code,name in names.items():self.store.sql(db,'INSERT INTO languages VALUES (?,?) ON CONFLICT(code) DO NOTHING',(code,name))
            for item in p:
                if not provider_id or item.id==provider_id:added_p+=self._insert_provider(db,item)
            for item in m:
                if provider_id and item.provider!=provider_id:continue
                if item.id in self._models:skipped+=1;continue
                expected=next(x.adapter for x in p if x.id==item.provider)
                actual=self.store.sql(db,'SELECT adapter FROM providers WHERE id=?',(item.provider,)).fetchone()
                if not actual or actual['adapter']!=expected or (allow_model and not allow_model(item)):skipped+=1;continue
                added_m+=self._insert_model(db,item)
        self.reload()
        return dict(providers_added=added_p,models_added=added_m,models_skipped=skipped)
    def verify_languages(self,id,codes):
        codes=list(dict.fromkeys(x for x in codes if re.fullmatch(r'[a-z]{2,3}(?:-[a-z0-9]{2,8})?',x)))
        if not codes:return
        with self.lock,self.store.conn() as db:
            q=self.store.sql
            q(db,'DELETE FROM model_languages WHERE model_id=?',(id,))
            for code in codes:
                q(db,'INSERT INTO languages VALUES (?,?) ON CONFLICT(code) DO NOTHING',(code,self._languages.get(code,code.upper())))
                q(db,'INSERT INTO model_languages VALUES (?,?)',(id,code))
            q(db,"UPDATE models SET language_status='verified' WHERE id=?",(id,))
        self.reload()
