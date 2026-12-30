"""Actual WS pause/resume and linked history regression (local native engine)."""
import asyncio,json,os,subprocess
import httpx,websockets
BASE=os.getenv('TEST_BASE_URL','http://127.0.0.1:7860')
HEAD={'X-API-Key':os.environ['APP_API_KEY']}
WS=BASE.replace('http','ws',1)+'/api/v1/ws/transcribe'
async def capture(pcm,parent=None,pause=False):
    async with websockets.connect(WS,additional_headers=HEAD,proxy=None) as ws:
        await ws.send(json.dumps(dict(type='start',language='en',model_id='en',protocol=2,review=True,continuation_of=parent)))
        ready=json.loads(await ws.recv());assert ready['type']=='ready',ready
        async def until(kind):
            async for raw in ws:
                e=json.loads(raw)
                assert e['type']!='error',e
                if e['type']==kind:return e
            raise AssertionError('No '+kind)
        async def send(p):
            for i in range(0,len(p),3200):await ws.send(p[i:i+3200])
        if pause:
            pos=75200
            await send(pcm[:pos]);await ws.send('{"type":"pause"}')
            a=await until('paused');assert a['received_seconds']==pos/32000,a
            await asyncio.sleep(.5)
            await ws.send('{"type":"resume"}')
            b=await until('resumed');assert b['received_seconds']==a['received_seconds']
            await send(pcm[pos:])
        else:await send(pcm)
        await ws.send('{"type":"stop"}')
        result=await until('completed')
        assert result['capture_complete'] and result['received_seconds']==result['processed_seconds']==result['reviewed_seconds']==len(pcm)/32000,result
        assert result['text'],result
        return result
async def main():
    pcm=subprocess.check_output(['ffmpeg','-v','error','-f','lavfi','-i','flite=text=The recording has been paused and will continue after the break. The next section belongs to the same conversation.:voice=slt','-ar','16000','-ac','1','-f','s16le','-'])
    a=await capture(pcm,pause=True);b=await capture(pcm[:96000],parent=a['id'])
    assert b['continuation_of']==a['id']
    async with httpx.AsyncClient(base_url=BASE,headers=HEAD,trust_env=False) as h:
        chain=(await h.get('/api/v1/transcriptions/'+b['id']+'/chain')).json()
        assert [x['id'] for x in chain]==[a['id'],b['id']],chain
        await h.delete('/api/v1/transcriptions/'+a['id'])
        child=(await h.get('/api/v1/transcriptions/'+b['id'])).json()
        assert child['continuation_of'] is None and child['text']==b['text']
        await h.delete('/api/v1/transcriptions/'+b['id'])
    print('PASS native pause/resume: exact accepted audio, linked continuation, parent deletion preserves child')
asyncio.run(main())
