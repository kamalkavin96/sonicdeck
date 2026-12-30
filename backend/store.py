import sqlite3, json, hashlib, secrets, base64, binascii
from contextlib import contextmanager
from datetime import datetime, timezone
from . import config as c

def now(): return datetime.now(timezone.utc).isoformat()
def digest(key): return hashlib.sha256(key.encode()).hexdigest()
# Snapshot of executed model, not a foreign key to the mutable model registry.
PROVENANCE='p.provider,p.provider_id,p.provider_name,p.model_id,p.model_name,p.model_artifact,p.model_revision,p.audio_profile,l.capture_complete,l.finish_reason,l.received_seconds,l.processed_seconds,l.reviewed_seconds,l.review_failed,l.retained_segments,l.review_enabled,r.review_model_id,r.review_model_name,r.review_model_artifact,r.review_model_revision,r.review_provider_name,r.multilingual_sections,r.multilingual_failures,t.parent_id AS continuation_of'
FROM_HISTORY=' FROM transcripts LEFT JOIN transcript_provenance p ON p.transcript_id=transcripts.id LEFT JOIN transcript_live_metrics l ON l.transcript_id=transcripts.id LEFT JOIN transcript_correction r ON r.transcript_id=transcripts.id LEFT JOIN transcript_continuation t ON t.transcript_id=transcripts.id'

def history_row(row):
    item=dict(row)
    for key in ('capture_complete','review_enabled'):
        if item.get(key) is not None:item[key]=bool(item[key])
    return item

class Store:
    def __init__(self,url):
        self.url=url; self.pg=url.startswith(('postgresql://','postgres://','postgresql+psycopg://','postgres+psycopg://'))
        if not self.pg:
            if not url.startswith('sqlite:///'): raise ValueError('Use sqlite:/// or postgresql://')
            self.path=c.path(url[10:]); self.path.parent.mkdir(parents=True,exist_ok=True)
    @contextmanager
    def conn(self):
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row
            db=psycopg.connect(self.url.replace('+psycopg',''),row_factory=dict_row)
        else:
            db=sqlite3.connect(self.path,timeout=15); db.row_factory=sqlite3.Row; db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db; db.commit()
        except BaseException: db.rollback(); raise
        finally: db.close()
    def sql(self,db,q,args=()): return db.execute(q.replace('?','%s') if self.pg else q,args)
    def init(self):
        with self.conn() as db:
            self.sql(db,'CREATE TABLE IF NOT EXISTS transcripts (id TEXT PRIMARY KEY, created TEXT NOT NULL, language TEXT NOT NULL, source TEXT NOT NULL, seconds REAL NOT NULL, text TEXT NOT NULL, words TEXT NOT NULL)')
            self.sql(db,'CREATE TABLE IF NOT EXISTS transcript_provenance (transcript_id TEXT PRIMARY KEY REFERENCES transcripts(id) ON DELETE CASCADE,provider TEXT,provider_id TEXT,provider_name TEXT,model_id TEXT,model_name TEXT,model_artifact TEXT,model_revision TEXT,audio_profile TEXT)')
            self.sql(db,'CREATE TABLE IF NOT EXISTS transcript_live_metrics (transcript_id TEXT PRIMARY KEY REFERENCES transcripts(id) ON DELETE CASCADE,capture_complete BOOLEAN NOT NULL,finish_reason TEXT NOT NULL,received_seconds DOUBLE PRECISION NOT NULL,processed_seconds DOUBLE PRECISION NOT NULL,reviewed_seconds DOUBLE PRECISION NOT NULL,review_failed INTEGER NOT NULL,retained_segments INTEGER NOT NULL,review_enabled BOOLEAN NOT NULL)')
            self.sql(db,'CREATE TABLE IF NOT EXISTS transcript_correction (transcript_id TEXT PRIMARY KEY REFERENCES transcripts(id) ON DELETE CASCADE,review_model_id TEXT NOT NULL,review_model_name TEXT,review_model_artifact TEXT,review_model_revision TEXT,review_provider_name TEXT,multilingual_sections INTEGER NOT NULL,multilingual_failures INTEGER NOT NULL)')
            self.sql(db,'CREATE TABLE IF NOT EXISTS transcript_continuation (transcript_id TEXT PRIMARY KEY REFERENCES transcripts(id) ON DELETE CASCADE,parent_id TEXT REFERENCES transcripts(id) ON DELETE SET NULL)')
            self.sql(db,'CREATE INDEX IF NOT EXISTS idx_transcript_provenance_model ON transcript_provenance(model_id)')
            self.sql(db,'CREATE INDEX IF NOT EXISTS idx_transcripts_created_id ON transcripts (created DESC, id DESC)')
            self.sql(db,'CREATE INDEX IF NOT EXISTS idx_transcripts_lang_created ON transcripts (language, created DESC, id DESC)')
            self.sql(db,'CREATE INDEX IF NOT EXISTS idx_transcripts_source_created ON transcripts (source, created DESC, id DESC)')
            self.sql(db,'CREATE INDEX IF NOT EXISTS idx_transcripts_dashboard ON transcripts (language,source,seconds)')
            self.sql(db,'CREATE TABLE IF NOT EXISTS api_keys (id TEXT PRIMARY KEY, name TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, created TEXT NOT NULL)')
            self.sql(db,'CREATE TABLE IF NOT EXISTS disabled_api_keys (id TEXT PRIMARY KEY)')
    def dashboard(self):
        with self.conn() as db:
            rows=self.sql(db,'SELECT language,source,COUNT(*) AS count,COALESCE(SUM(seconds),0) AS seconds FROM transcripts GROUP BY language,source').fetchall()
            history=dict(total=0,english=0,tamil=0,other=0,live=0,file=0,seconds=0,by_language={})
            for r in rows:
                n=r['count'];history['total']+=n;history['seconds']+=r['seconds']
                code=r['language'];history['by_language'][code]=history['by_language'].get(code,0)+n
                history['english' if code=='en' else 'tamil' if code=='ta' else 'other']+=n
                if r['source'] in ('live','file'): history[r['source']]+=n
            keys=self.sql(db,'SELECT COUNT(*) AS total,COUNT(d.id) AS inactive FROM api_keys k LEFT JOIN disabled_api_keys d ON k.id=d.id').fetchone()
            return dict(history=history,keys=dict(total=keys['total'],inactive=keys['inactive'],active=keys['total']-keys['inactive']))
    def bulk_delete(self,ids):
        with self.conn() as db:
            count=0
            for i in range(0,len(ids),200):
                chunk=ids[i:i+200];count+=self.sql(db,'DELETE FROM transcripts WHERE id IN ('+','.join('?' for _ in chunk)+')',chunk).rowcount
            return count
    def bulk_rows(self,ids):
        # Bound memory and SQLite parameter count; stream at most a small batch at once.
        for i in range(0,len(ids),20):
            chunk=ids[i:i+20]
            with self.conn() as db:
                rows=[history_row(r) for r in self.sql(db,'SELECT transcripts.*,'+PROVENANCE+FROM_HISTORY+' WHERE id IN ('+','.join('?' for _ in chunk)+') ORDER BY created DESC,id DESC',chunk)]
            for r in rows:
                r['words']=json.loads(r['words']);yield r
    def set_key_active(self,id,active):
        with self.conn() as db:
            if not self.sql(db,'SELECT id FROM api_keys WHERE id=?',(id,)).fetchone(): return False
            if active:self.sql(db,'DELETE FROM disabled_api_keys WHERE id=?',(id,))
            else:self.sql(db,'INSERT INTO disabled_api_keys (id) VALUES (?) ON CONFLICT (id) DO NOTHING',(id,))
            return True
    def record(self,item):
        if not c.runtime().save_transcripts: return
        with self.conn() as db:
            self.sql(db,'INSERT INTO transcripts VALUES (?,?,?,?,?,?,?)',(item['id'],now(),item['language'],item['source'],item['seconds'],item['text'],json.dumps(item['words'],ensure_ascii=False)))
            if item.get('model_id'):
                self.sql(db,'INSERT INTO transcript_provenance VALUES (?,?,?,?,?,?,?,?,?)',(item['id'],*[item.get(k) for k in ('provider','provider_id','provider_name','model_id','model_name','model_artifact','model_revision','audio_profile')]))
            if 'capture_complete' in item:
                self.sql(db,'INSERT INTO transcript_live_metrics VALUES (?,?,?,?,?,?,?,?,?)',(item['id'],*[item[k] for k in ('capture_complete','finish_reason','received_seconds','processed_seconds','reviewed_seconds','review_failed','retained_segments','review_enabled')]))
            if item.get('review_model_id'):
                self.sql(db,'INSERT INTO transcript_correction VALUES (?,?,?,?,?,?,?,?)',(item['id'],*[item.get(k) for k in ('review_model_id','review_model_name','review_model_artifact','review_model_revision','review_provider_name')],item.get('multilingual_sections',0),item.get('multilingual_failures',0)))
            if item.get('continuation_of'):
                # Parent could have been removed during a recording: keep the new transcript.
                self.sql(db,'INSERT INTO transcript_continuation (transcript_id,parent_id) SELECT ?,id FROM transcripts WHERE id=?',(item['id'],item['continuation_of']))
    def chain(self,id):
        result=[];seen=set()
        while id and id not in seen and len(result)<50:
            seen.add(id);item=self.get(id)
            if not item:break
            result.append(item);id=item.get('continuation_of')
        return list(reversed(result))
    def history(self):
        with self.conn() as db: return [history_row(r) for r in self.sql(db,'SELECT id,created,language,source,seconds,text,'+PROVENANCE+FROM_HISTORY+' ORDER BY created DESC LIMIT 200')]
    def history_page(self,limit=50,cursor=None,search='',language='',source='',model_id=''):
        # Cursor pagination on indexed ordering, deterministic even for tied timestamps.
        where=[]; args=[]
        if search:
            escaped=search.lower().replace('!','!!').replace('%','!%').replace('_','!_')
            pattern='%'+escaped+'%'
            where.append("(LOWER(text) LIKE ? ESCAPE '!' OR LOWER(language) LIKE ? ESCAPE '!' OR LOWER(id) LIKE ? ESCAPE '!' OR LOWER(COALESCE(p.model_name,'')) LIKE ? ESCAPE '!' OR LOWER(COALESCE(p.provider_name,'')) LIKE ? ESCAPE '!' OR LOWER(COALESCE(p.model_id,'')) LIKE ? ESCAPE '!' OR LOWER(COALESCE(p.model_artifact,'')) LIKE ? ESCAPE '!' OR LOWER(COALESCE(r.review_model_name,'')) LIKE ? ESCAPE '!' OR LOWER(COALESCE(r.review_model_artifact,'')) LIKE ? ESCAPE '!')")
            args.extend([pattern]*9)
        if language: where.append('language=?'); args.append(language)
        if source: where.append('source=?'); args.append(source)
        if model_id: where.append('(p.model_id=? OR r.review_model_id=?)'); args.extend([model_id,model_id])
        base=' WHERE '+' AND '.join(where) if where else ''
        with self.conn() as db:
            if not cursor:
                total=self.sql(db,'SELECT COUNT(*) AS total'+FROM_HISTORY+base,args).fetchone()['total']
                all_total=self.sql(db,'SELECT COUNT(*) AS total FROM transcripts').fetchone()['total']
            else:
                total=all_total=None
                try:
                    data=json.loads(base64.urlsafe_b64decode(cursor+'='*(-len(cursor)%4)))
                    if not isinstance(data,list) or len(data)!=2 or not all(isinstance(x,str) and 0<len(x)<=100 for x in data): raise ValueError('Invalid cursor')
                    created,id=data
                except (ValueError,TypeError,UnicodeError,binascii.Error) as e: raise ValueError('Invalid history cursor') from e
                where.append('(created < ? OR (created = ? AND id < ?))'); args.extend([created,created,id])
            clause=' WHERE '+' AND '.join(where) if where else ''
            rows=[history_row(r) for r in self.sql(db,'SELECT id,created,language,source,seconds,SUBSTR(text,1,500) AS text,LENGTH(text) AS text_length,'+PROVENANCE+FROM_HISTORY+clause+' ORDER BY created DESC,id DESC LIMIT ?',args+[limit+1])]
        more=len(rows)>limit; rows=rows[:limit]
        next_cursor=None
        if more and rows:
            end=rows[-1]
            next_cursor=base64.urlsafe_b64encode(json.dumps([end['created'],end['id']],separators=(',',':')).encode()).decode().rstrip('=')
        return dict(items=rows,next_cursor=next_cursor,total=total,all_total=all_total)
    def get(self,id):
        with self.conn() as db: row=self.sql(db,'SELECT transcripts.*,'+PROVENANCE+FROM_HISTORY+' WHERE id=?',(id,)).fetchone()
        if row is None: return None
        r=history_row(row); r['words']=json.loads(r['words']); return r
    def delete(self,id):
        with self.conn() as db: return self.sql(db,'DELETE FROM transcripts WHERE id=?',(id,)).rowcount
    def valid(self,key):
        with self.conn() as db: return self.sql(db,'SELECT k.id FROM api_keys k LEFT JOIN disabled_api_keys d ON k.id=d.id WHERE k.digest=? AND d.id IS NULL',(digest(key),)).fetchone() is not None
    def keys(self):
        with self.conn() as db: return [dict(id=r['id'],name=r['name'],created=r['created'],active=not bool(r['disabled'])) for r in self.sql(db,'SELECT k.id,k.name,k.created,d.id AS disabled FROM api_keys k LEFT JOIN disabled_api_keys d ON k.id=d.id ORDER BY k.created DESC')]
    def create_key(self,name):
        import uuid
        id=str(uuid.uuid4()); key=secrets.token_urlsafe(32)
        with self.conn() as db: self.sql(db,'INSERT INTO api_keys VALUES (?,?,?,?)',(id,name,digest(key),now()))
        return dict(id=id,name=name,key=key)
    def revoke(self,id):
        with self.conn() as db:
            self.sql(db,'DELETE FROM disabled_api_keys WHERE id=?',(id,))
            return self.sql(db,'DELETE FROM api_keys WHERE id=?',(id,)).rowcount
