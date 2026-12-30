"""Relational catalog, migration, restoration, cascade and transcription snapshots."""
import json,os,tempfile
from pathlib import Path
from fastapi.testclient import TestClient
def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATA_DIR=tmp,DATABASE_URL=f'sqlite:///{tmp}/registry.db',APP_API_KEY='sonicdeck-registry-admin-123456')
        from backend.main import app,registry,store
        from backend.registry import Registry
        head={'X-API-Key':os.environ['APP_API_KEY']}
        # Simulate V1.4 with a removed seed model and a custom provider.
        store.init()
        p,m,a,_=registry._seed()
        with store.conn() as db:
            db.execute('CREATE TABLE registry_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            db.execute('CREATE TABLE registry_providers(id TEXT PRIMARY KEY,definition TEXT NOT NULL)')
            db.execute('CREATE TABLE registry_models(id TEXT PRIMARY KEY,provider_id TEXT NOT NULL,definition TEXT NOT NULL)')
            db.executemany('INSERT INTO registry_meta VALUES (?,?)',[('native_artifacts',json.dumps(a)),('seed_version','1')])
            db.executemany('INSERT INTO registry_providers VALUES (?,?)',[(x.id,x.model_dump_json()) for x in p])
            db.execute('INSERT INTO registry_providers VALUES (?,?)',('custom',json.dumps(dict(id='custom',name='Custom',adapter='discovery'))))
            db.executemany('INSERT INTO registry_models VALUES (?,?,?)',[(x.id,x.provider,json.dumps(x.model_dump(exclude={'languages'}))) for x in m if x.id!='tiny'])
            db.execute('INSERT INTO registry_models VALUES (?,?,?)',('custom-model','custom',json.dumps(dict(id='custom-model',provider='custom',name='My model'))))
            db.execute('INSERT INTO transcripts VALUES (?,?,?,?,?,?,?)',('old','2025-01-01','en','file',1,'old','[]'))
        with TestClient(app) as h:
            initial=h.get('/api/v1/registry',headers=head).json()
            assert initial['schema_version']==2 and 'tiny' not in {x['id'] for x in initial['models']}
            assert any(x['id']=='custom-model' for x in initial['models'])
            assert len(list((Path(tmp)/'.backups').glob('*.db')))==1
            with store.conn() as db:
                tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                assert {'providers','models','languages','model_languages','transcript_provenance'}<=tables
                assert not {'registry_models','registry_providers'}&tables
                assert db.execute("SELECT COUNT(*) FROM model_languages").fetchone()[0]>100
                assert db.execute("PRAGMA foreign_key_check").fetchall()==[]
            key=h.post('/api/v1/keys',headers=head,json={'name':'client'}).json()['key']
            assert h.get('/api/v1/registry',headers={'X-API-Key':key}).status_code==403
            p={'id':'local-whisper','name':'Local experimental','adapter':'whisper'}
            assert h.post('/api/v1/registry/providers',headers=head,json=p).status_code==200
            m={'id':'personal-tiny','provider':p['id'],'name':'Custom Tiny','repository':'Systran/faster-whisper-tiny','languages':['en','ta']}
            assert h.post('/api/v1/registry/models',headers=head,json=m).status_code==200
            assert h.delete('/api/v1/registry/providers/'+p['id'],headers=head).status_code==400
            store.record(dict(id='new',language='ta',source='file',seconds=2,text='hello',words=[],audio_profile='speech',**registry.provenance(m['id'])))
            assert h.delete('/api/v1/registry/providers/'+p['id']+'?confirm=true',headers=head).status_code==200
            with store.conn() as db:assert db.execute("SELECT COUNT(*) FROM model_languages WHERE model_id='personal-tiny'").fetchone()[0]==0
            assert h.get('/api/v1/transcriptions/new',headers=head).json()['model_name']=='Custom Tiny'
            assert h.get('/api/v1/transcriptions/old',headers=head).json()['model_id'] is None
            assert h.get('/api/v1/transcriptions/page?search=Custom%20Tiny',headers=head).json()['total']==1
            assert h.post('/api/v1/registry/restore',headers=head,json={}).status_code==400
            restored=h.post('/api/v1/registry/restore',headers=head,json={'provider_id':'tinyasr','confirm':True});assert restored.status_code==200,restored.text
            assert h.delete('/api/v1/registry/providers/tinyasr?confirm=true',headers=head).status_code==200
            assert h.get('/api/v1/models',headers=head).json()==[]
            assert h.get('/api/v1/languages',headers=head).json()==[]
            again=Registry(store,seed_dir=Path(tmp)/'missing-seed');again.init();assert not again.models('tinyasr')
            restored=h.post('/api/v1/registry/restore',headers=head,json={'confirm':True});assert restored.status_code==200,restored.text
            assert 'tiny' in {x['id'] for x in restored.json()['models']}
            assert any(x['id']=='custom-model' for x in restored.json()['models'])
            assert h.get('/api/v1/languages',headers=head).json()
            assert h.delete('/api/v1/transcriptions/new',headers=head).status_code==200
            with store.conn() as db:assert db.execute("SELECT COUNT(*) FROM transcript_provenance WHERE transcript_id='new'").fetchone()[0]==0
        print('PASS: legacy migration, relational constraints, no reseed, snapshot, confirmed cascade, provider/full restore, auth')
if __name__=='__main__':main()
