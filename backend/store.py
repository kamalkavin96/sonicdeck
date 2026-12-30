import sqlite3, json, hashlib, secrets, base64, binascii
from contextlib import contextmanager
from datetime import datetime, timezone
from . import config as c

def now(): return datetime.now(timezone.utc).isoformat()
def digest(key): return hashlib.sha256(key.encode()).hexdigest()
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
            db=sqlite3.connect(self.path,timeout=15); db.row_factory=sqlite3.Row
        try:
            yield db; db.commit()
        except BaseException: db.rollback(); raise
        finally: db.close()
    def sql(self,db,q,args=()): return db.execute(q.replace('?','%s') if self.pg else q,args)
    def init(self):
        with self.conn() as db:
            self.sql(db,'CREATE TABLE IF NOT EXISTS transcripts (id TEXT PRIMARY KEY, created TEXT NOT NULL, language TEXT NOT NULL, source TEXT NOT NULL, seconds REAL NOT NULL, text TEXT NOT NULL, words TEXT NOT NULL)')
            self.sql(db,'CREATE INDEX IF NOT EXISTS idx_transcripts_created_id ON transcripts (created DESC, id DESC)')
            self.sql(db,'CREATE INDEX IF NOT EXISTS idx_transcripts_lang_created ON transcripts (language, created DESC, id DESC)')
            self.sql(db,'CREATE INDEX IF NOT EXISTS idx_transcripts_source_created ON transcripts (source, created DESC, id DESC)')
            self.sql(db,'CREATE TABLE IF NOT EXISTS api_keys (id TEXT PRIMARY KEY, name TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, created TEXT NOT NULL)')
    def record(self,item):
        if not c.runtime().save_transcripts: return
        with self.conn() as db: self.sql(db,'INSERT INTO transcripts VALUES (?,?,?,?,?,?,?)',(item['id'],now(),item['language'],item['source'],item['seconds'],item['text'],json.dumps(item['words'],ensure_ascii=False)))
    def history(self):
        with self.conn() as db: return [dict(r) for r in self.sql(db,'SELECT id,created,language,source,seconds,text FROM transcripts ORDER BY created DESC LIMIT 200')]
    def history_page(self,limit=50,cursor=None,search='',language='',source=''):
        # Cursor pagination on indexed ordering, deterministic even for tied timestamps.
        where=[]; args=[]
        if search:
            escaped=search.lower().replace('!','!!').replace('%','!%').replace('_','!_')
            pattern='%'+escaped+'%'
            where.append("(LOWER(text) LIKE ? ESCAPE '!' OR LOWER(language) LIKE ? ESCAPE '!' OR LOWER(id) LIKE ? ESCAPE '!')")
            args.extend([pattern]*3)
        if language: where.append('language=?'); args.append(language)
        if source: where.append('source=?'); args.append(source)
        base=' WHERE '+' AND '.join(where) if where else ''
        with self.conn() as db:
            if not cursor:
                total=self.sql(db,'SELECT COUNT(*) AS total FROM transcripts'+base,args).fetchone()['total']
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
            rows=[dict(r) for r in self.sql(db,'SELECT id,created,language,source,seconds,SUBSTR(text,1,500) AS text,LENGTH(text) AS text_length FROM transcripts'+clause+' ORDER BY created DESC,id DESC LIMIT ?',args+[limit+1])]
        more=len(rows)>limit; rows=rows[:limit]
        next_cursor=None
        if more and rows:
            end=rows[-1]
            next_cursor=base64.urlsafe_b64encode(json.dumps([end['created'],end['id']],separators=(',',':')).encode()).decode().rstrip('=')
        return dict(items=rows,next_cursor=next_cursor,total=total,all_total=all_total)
    def get(self,id):
        with self.conn() as db: row=self.sql(db,'SELECT * FROM transcripts WHERE id=?',(id,)).fetchone()
        if row is None: return None
        r=dict(row); r['words']=json.loads(r['words']); return r
    def delete(self,id):
        with self.conn() as db: return self.sql(db,'DELETE FROM transcripts WHERE id=?',(id,)).rowcount
    def valid(self,key):
        with self.conn() as db: return self.sql(db,'SELECT id FROM api_keys WHERE digest=?',(digest(key),)).fetchone() is not None
    def keys(self):
        with self.conn() as db: return [dict(r) for r in self.sql(db,'SELECT id,name,created FROM api_keys ORDER BY created DESC')]
    def create_key(self,name):
        import uuid
        id=str(uuid.uuid4()); key=secrets.token_urlsafe(32)
        with self.conn() as db: self.sql(db,'INSERT INTO api_keys VALUES (?,?,?,?)',(id,name,digest(key),now()))
        return dict(id=id,name=name,key=key)
    def revoke(self,id):
        with self.conn() as db: return self.sql(db,'DELETE FROM api_keys WHERE id=?',(id,)).rowcount
