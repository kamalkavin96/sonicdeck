"""Native WS integration: burst 70+ seconds of synthetic speech and audit every sample.
Run against a server with installed English package: APP_API_KEY=... python tests/long_live.py
"""
import asyncio,json,os,subprocess,tempfile,time
from pathlib import Path
import httpx,websockets
BASE=os.getenv('TEST_BASE_URL','http://127.0.0.1:7860')
KEY=os.environ['APP_API_KEY'];HEAD={'X-API-Key':KEY};WS=BASE.replace('http','ws',1)+'/api/v1/ws/transcribe'
async def main():
    text=' '.join(['This is a continuous conversation about the project. We are testing the speech recognition system to ensure that all incoming audio reaches the server. The background decoder must preserve the sequence of speech even when processing falls behind. Please remember to verify the final report and listen carefully to every sentence.']*5)
    with tempfile.TemporaryDirectory() as tmp:
        f=Path(tmp)/'speech.txt';f.write_text(text)
        pcm=subprocess.check_output(['ffmpeg','-v','error','-f','lavfi','-i',f'flite=textfile={f}:voice=slt','-ar','16000','-ac','1','-f','s16le','-'])
    # Bound the test to about 85s while ensuring multiple complete 5s windows.
    pcm=pcm[:85*32000];expected=len(pcm)/32000
    assert expected>60
    async with httpx.AsyncClient(base_url=BASE,headers=HEAD,timeout=300,trust_env=False) as h:
        async with websockets.connect(WS,additional_headers=HEAD,proxy=None,max_size=16*1024*1024) as ws:
            await ws.send(json.dumps(dict(type='start',language='auto',model_id='en',protocol=2,review=True,sample_rate=16000,channels=1,encoding='pcm_s16le')))
            ready=json.loads(await ws.recv());assert ready['type']=='ready' and ready['protocol']==2
            segments={};events=[];lag=0;t=time.monotonic()
            async def send():
                for i in range(0,len(pcm),3200):await ws.send(pcm[i:i+3200])
                await ws.send('{"type":"stop"}')
            async def receive():
                nonlocal lag
                async for raw in ws:
                    e=json.loads(raw);kind=e['type'];events.append(kind)
                    if kind=='error':raise AssertionError(e)
                    if kind=='segment':segments[e['segment_id']]=e
                    if kind=='progress':lag=max(lag,e['pending_seconds'])
                    if kind=='language':assert e['model_artifact']=='en-ru-uk.tzf'
                    if kind=='completed':return e
                raise AssertionError('No final result')
            _,item=await asyncio.wait_for(asyncio.gather(send(),receive()),300)
            assert item['capture_complete'] and item['received_seconds']==round(expected,3)==item['processed_seconds']==item['reviewed_seconds'],item
            assert item['review_failed']==0 and item['model_id']=='en' and item['model_artifact']=='en-ru-uk.tzf'
            assert len(segments)==int((expected+4.999)//5) and all(s['status'] in ('reviewed','retained','quiet','unrecognized') for s in segments.values()),segments
            assert sum(bool(s['text']) for s in segments.values())>=len(segments)-1,segments
            assert item['words'][0]['start']<5 and item['words'][-1]['end']>expected-5
            assert all(a['start']<=b['start']+.5 for a,b in zip(item['words'],item['words'][1:])), 'out-of-order words'
            saved=(await h.get('/api/v1/transcriptions/'+item['id'])).json()
            assert saved['capture_complete'] is True and saved['model_artifact']=='en-ru-uk.tzf'
            assert saved['received_seconds']==saved['processed_seconds']==saved['reviewed_seconds']
            found=(await h.get('/api/v1/transcriptions/page',params={'search':'en-ru-uk'})).json()
            assert any(x['id']==item['id'] for x in found['items'])
            print(f'PASS: {expected:.2f}s audio, {len(segments)} reviewed sections, {len(item["words"])} recognized words, peak backlog {lag:.1f}s, elapsed {time.monotonic()-t:.1f}s',flush=True)
            await h.delete('/api/v1/transcriptions/'+item['id'])
        # Fast mode manual package, and graceful disconnect with accepted audio.
        async with websockets.connect(WS,additional_headers=HEAD,proxy=None) as ws:
            await ws.send(json.dumps(dict(type='start',language='en',model_id='en',protocol=2,review=False)))
            ready=json.loads(await ws.recv());assert ready['model_artifact']=='en-ru-uk.tzf'
            sid=ready['session_id']
            for i in range(0,8*32000,3200):await ws.send(pcm[i:i+3200])
            await ws.send('{"type":"ping"}')
            while True:
                event=json.loads(await ws.recv())
                if event['type']=='pong':break
        # The server finishes the accepted audio independently of the client.
        for _ in range(120):
            r=await h.get('/api/v1/transcriptions/'+sid)
            if r.status_code==200:break
            await asyncio.sleep(.5)
        assert r.status_code==200,r.text
        item=r.json();assert item['capture_complete'] is False and item['received_seconds']==8==item['processed_seconds']
        await h.delete('/api/v1/transcriptions/'+sid)
        print('PASS: disconnect recovery of 8s accepted audio, interrupted history flag, exact package, fast mode',flush=True)
asyncio.run(main())
