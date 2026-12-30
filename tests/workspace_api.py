"""Integration test for v1.2 paging, permissions, and settings. Uses a temporary database."""
import os, tempfile
from pathlib import Path
from fastapi.testclient import TestClient

def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATA_DIR=tmp,DATABASE_URL=f'sqlite:///{tmp}/test.db',APP_API_KEY='workspace-test-admin-key-123456')
        from backend.main import app,store
        from backend import config
        headers={'X-API-Key':config.KEY}
        with TestClient(app) as client:
            with store.conn() as db:
                db.executemany('INSERT INTO transcripts VALUES (?,?,?,?,?,?,?)',[
                    (f'id-{i:04d}','2026-12-30T00:00:00+00:00','ta' if i%2 else 'en','live' if i%3 else 'file',3.0,
                     f'record {i:04d} 100%_complete '+('words '*150),'[]') for i in range(1000)])
            route='/api/v1/transcriptions/page'
            assert client.get(route).status_code==401
            key=client.post('/api/v1/keys',headers=headers,json={'name':'client test'}).json()['key']
            assert client.get(route,headers={'X-API-Key':key}).status_code==403
            assert client.get('/api/v1/settings',headers={'X-API-Key':key}).status_code==403
            ids=[]; cursor=None
            for page in range(20):
                r=client.get(route,headers=headers,params={'limit':50,**({'cursor':cursor} if cursor else {})});r.raise_for_status()
                payload=r.json();assert len(payload['items'])==50
                assert all(len(row['text'])<=500 and row['text_length']>500 for row in payload['items'])
                if page==0: assert payload['total']==1000 and payload['all_total']==1000
                else: assert payload['total'] is None
                ids.extend(x['id'] for x in payload['items']);cursor=payload['next_cursor']
            assert cursor is None and len(set(ids))==1000 and ids==sorted(ids,reverse=True)
            assert client.get(route,headers=headers,params={'search':'100%_complete','language':'ta'}).json()['total']==500
            assert client.get(route,headers=headers,params={'search':'record 0997'}).json()['total']==1
            assert client.get(route,headers=headers,params={'search':'%missing'}).json()['total']==0
            assert client.get(route,headers=headers,params={'cursor':'not-valid'}).status_code==400
            assert client.get(route,headers=headers,params={'limit':101}).status_code==422
            assert len(client.get('/api/v1/transcriptions/id-0000',headers=headers).json()['text'])>500
            assert len(client.get('/api/v1/transcriptions',headers=headers).json())==200
            values=client.get('/api/v1/settings',headers=headers).json()['values']
            assert client.put('/api/v1/settings',headers=headers,json={**values,'max_concurrent_sessions':0}).status_code==422
            assert client.put('/api/v1/settings',headers=headers,json={**values,'allowed_origins':['*']}).status_code==422
            modified={**values,'max_concurrent_sessions':7,'port':7870,'save_transcripts':False}
            saved=client.put('/api/v1/settings',headers=headers,json=modified)
            assert saved.status_code==200 and saved.json()['restart_required']
            assert config.runtime().max_concurrent_sessions==7
            assert config._load().port==7870 and Path(config.SETTINGS_PATH).is_file()
            assert client.get('/api/v1/status',headers=headers).json()['capacity']==7
            assert 'APP_API_KEY' not in saved.text and config.KEY not in saved.text
            store.record({'id':'not-saved','language':'en','source':'file','seconds':1,'text':'test','words':[]})
            assert store.get('not-saved') is None
        print('PASS: 1,000 rows, 20 cursor pages, filters, preview/full text, auth, validation, persistence and dynamic limits.')
if __name__=='__main__': main()
