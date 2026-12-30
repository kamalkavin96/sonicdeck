"""Test metrics, bulk full-text export, disable/enable keys, optional provider guards."""
import os,tempfile
from fastapi.testclient import TestClient
def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATA_DIR=tmp,DATABASE_URL=f'sqlite:///{tmp}/test.db',APP_API_KEY='sonicdeck-testing-admin-123456789')
        from backend.main import app,store,providers
        from backend import config
        head={'X-API-Key':config.KEY}
        with TestClient(app) as h:
            with store.conn() as db:
                db.executemany('INSERT INTO transcripts VALUES (?,?,?,?,?,?,?)',[(str(i),'2026-12-30T00:00:00+00:00',('en','ta','hi')[i%3],('live','file')[i%2],3,'long text '+('word '*200),'[]') for i in range(1000)])
            metrics=h.get('/api/v1/dashboard',headers=head).json()
            assert metrics['history']['total']==1000 and metrics['history']['english']==334 and metrics['history']['tamil']==333 and metrics['history']['other']==333
            assert metrics['history']['seconds']==3000 and metrics['history']['live']==500
            assert metrics['models']['total']==metrics['models']['native_total']+5
            created=h.post('/api/v1/keys',headers=head,json={'name':'test key'}).json();kid=created['id'];client={'X-API-Key':created['key']}
            assert h.get('/api/v1/dashboard',headers=client).status_code==403
            assert h.get('/api/v1/status',headers=client).status_code==200
            assert h.patch('/api/v1/keys/'+kid,headers=head,json={'active':False}).status_code==200
            assert h.get('/api/v1/status',headers=client).status_code==401
            assert h.get('/api/v1/dashboard',headers=head).json()['keys']=={'total':1,'active':0,'inactive':1}
            assert h.patch('/api/v1/keys/'+kid,headers=head,json={'active':True}).status_code==200
            assert h.get('/api/v1/status',headers=client).status_code==200
            assert h.get('/api/v1/keys',headers=head).json()[0]['active']
            ids=[str(i) for i in range(55)]+['0']
            assert h.post('/api/v1/transcriptions/bulk/export',headers=client,json={'ids':ids}).status_code==403
            r=h.post('/api/v1/transcriptions/bulk/export',headers=head,json={'ids':ids});r.raise_for_status();rows=r.json()
            assert len(rows)==55 and all(len(x['text'])>500 for x in rows)
            r=h.post('/api/v1/transcriptions/bulk/export?format=txt',headers=head,json={'ids':ids});r.raise_for_status();assert r.text.count('long text ')==55
            r=h.post('/api/v1/transcriptions/bulk/delete',headers=head,json={'ids':ids});assert r.json()['deleted']==55
            assert h.get('/api/v1/dashboard',headers=head).json()['history']['total']==945
            assert h.post('/api/v1/transcriptions/bulk/delete',headers=head,json={'ids':[]}).status_code==422
            assert h.post('/api/v1/transcriptions/bulk/delete',headers=head,json={'ids':[str(i) for i in range(501)]}).status_code==422
            catalog=h.get('/api/v1/providers',headers=head).json();assert len(catalog['whisper'])==5 and all(x['status']=='not_integrated' for x in catalog['discovery'])
            assert h.post('/api/v1/transcribe',headers=client,files={'file':('test.wav',b'hello')},data={'provider':'whisper','model_id':'tiny','language':'ta'}).status_code==409
            assert h.post('/api/v1/providers/whisper/tiny/download',headers=client).status_code==403
            assert h.delete('/api/v1/keys/'+kid,headers=head).status_code==200
        print('PASS: dashboard counts, 55 full-text exports/deletes, authorization, key lifecycle, provider discovery and missing-model guard')
if __name__=='__main__':main()
