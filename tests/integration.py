"""Real integration test against a running service. Requires FFmpeg with flite or supplied AUDIO_WAV.
Run: APP_API_KEY=... python tests/integration.py
Uses and deletes a disposable transcript/client key; does not mutate model files.
"""
import asyncio, json, os, pathlib, subprocess, tempfile, wave
import httpx, websockets
BASE=os.getenv('TEST_BASE_URL','http://127.0.0.1:7860'); KEY=os.environ['APP_API_KEY']; HEAD={'X-API-Key':KEY}
async def run():
    with tempfile.TemporaryDirectory() as tmp:
        path=pathlib.Path(os.environ.get('AUDIO_WAV',str(pathlib.Path(tmp)/'speech.wav')))
        if not path.exists(): subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',"flite=text='Hello and welcome to the speech recognition service. This is a live transcription test.':voice=slt",'-ar','16000','-ac','1',str(path)],check=True)
        pcm=subprocess.check_output(['ffmpeg','-v','error','-i',str(path),'-ar','16000','-ac','1','-f','s16le','-'])
        async with httpx.AsyncClient(base_url=BASE,timeout=300,trust_env=False) as h:
            assert (await h.get('/api/v1/status')).status_code==401
            assert (await h.get('/api/v1/health')).json()['native_installed']
            assert (await h.get('/openapi.json')).status_code==200
            assert (await h.get('/')).status_code==200
            assert (await h.get('/api/v1/status',headers=HEAD)).status_code==200
            key=(await h.post('/api/v1/keys',headers=HEAD,json={'name':'integration-test'})).json(); client={'X-API-Key':key['key']}
            try:
                assert (await h.get('/api/v1/transcriptions',headers=client)).status_code==403
                r=await h.post('/api/v1/transcribe',headers=client,files={'file':(path.name,path.read_bytes())},data={'language':'en'}); r.raise_for_status(); item=r.json(); assert item['text'].strip() and item['words'] and item['model_id'] and item['model_name'] and item['provider_name']; print('REST English:',item['text'],flush=True)
                saved=(await h.get('/api/v1/transcriptions/'+item['id'],headers=HEAD)).json(); assert saved['text']==item['text'] and saved['model_id']==item['model_id']
                assert (await h.delete('/api/v1/transcriptions/'+item['id'],headers=HEAD)).status_code==200
                r=await h.post('/api/v1/transcribe',headers=client,files={'file':(path.name,path.read_bytes())},data={'language':'auto'}); r.raise_for_status(); item=r.json(); assert item['language']=='en' and item['text']; print('REST Auto:',item['language'],item['confidence'],item['text'],flush=True); await h.delete('/api/v1/transcriptions/'+item['id'],headers=HEAD)
                async with websockets.connect(BASE.replace('http','ws',1)+'/api/v1/ws/transcribe',additional_headers=client,proxy=None,max_size=16*1024*1024) as ws:
                    await ws.send(json.dumps({'type':'start','language':'auto','sample_rate':16000,'channels':1,'encoding':'pcm_s16le'})); ready=json.loads(await ws.recv()); assert ready['type']=='ready'
                    assert len((await h.get('/api/v1/sessions',headers=HEAD)).json())>=1
                    async def send():
                        for i in range(0,len(pcm),3200): await ws.send(pcm[i:i+3200]); await asyncio.sleep(.015)
                        await ws.send('{"type":"stop"}')
                    async def receive():
                        types=set()
                        async for msg in ws:
                            e=json.loads(msg); types.add(e['type'])
                            if e['type']=='language': assert e['model_id'] and e['provider_name']
                            if e['type']=='error': raise AssertionError(e)
                            if e['type']=='completed':
                                assert e['text'] and e['language']=='en' and e['model_id'] and e['model_name']; assert {'partial','final','language'}<=types; print('WS events:',sorted(types),'text:',e['text'],flush=True); return e
                        raise AssertionError('Socket closed without completion')
                    _,item=await asyncio.gather(send(),receive()); await h.delete('/api/v1/transcriptions/'+item['id'],headers=HEAD)
                async with websockets.connect(BASE.replace('http','ws',1)+'/api/v1/ws/transcribe',proxy=None) as ws:
                    await ws.send('{"type":"start","api_key":"bad"}'); assert json.loads(await ws.recv())['type']=='error'
                if os.getenv('TAMIL_WAV'):
                    path=pathlib.Path(os.environ['TAMIL_WAV']); r=await h.post('/api/v1/transcribe',headers=client,files={'file':(path.name,path.read_bytes())},data={'language':'ta'}); r.raise_for_status(); item=r.json(); assert any('\u0b80'<=x<='\u0bff' for x in item['text']); print('REST Tamil:',item['text'],flush=True); await h.delete('/api/v1/transcriptions/'+item['id'],headers=HEAD)
            finally: await h.delete('/api/v1/keys/'+key['id'],headers=HEAD)
            assert (await h.get('/api/v1/status',headers=client)).status_code==401
            assert (await h.get('/api/v1/sessions',headers=HEAD)).json()==[]
    print('Integration assertions passed')
asyncio.run(run())
