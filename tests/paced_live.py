"""Real-time regression: verify intermediate recognition during 20–40s, not just EOF."""
import asyncio,json,os,subprocess,tempfile,time
from pathlib import Path
import httpx,websockets
BASE=os.getenv('TEST_BASE_URL','http://127.0.0.1:7860')
KEY=os.environ['APP_API_KEY'];HEAD={'X-API-Key':KEY};WS=BASE.replace('http','ws',1)+'/api/v1/ws/transcribe'
async def main():
    # Original synthetic speech, with a low-level stationary background signal.
    text=' '.join(['The continuous conversation is important. We are verifying the project, the microphone, and the incoming stream. Each part of the meeting should be recognized as it arrives. The speech continues without stopping.']*8)
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'speech.txt';path.write_text(text)
        pcm=subprocess.check_output(['ffmpeg','-v','error','-f','lavfi','-i',f'flite=textfile={path}:voice=slt','-f','lavfi','-i','anoisesrc=color=pink:amplitude=0.008:seed=4','-filter_complex','[0:a][1:a]amix=inputs=2:duration=first','-ar','16000','-ac','1','-f','s16le','-'])
    pcm=pcm[:60*32000];duration=len(pcm)/32000;assert duration==60
    async with httpx.AsyncClient(base_url=BASE,headers=HEAD,trust_env=False,timeout=120) as h,websockets.connect(WS,additional_headers=HEAD,proxy=None,max_size=16*1024*1024) as ws:
        await ws.send(json.dumps(dict(type='start',language='en',model_id='en',protocol=2,review=True)))
        ready=json.loads(await ws.recv());assert ready['type']=='ready' and ready['segment_seconds']==5
        start=time.monotonic();live={};drafts={};limits=[];updates=[];pending=set()
        async def send():
            for i in range(0,len(pcm),3200):
                await asyncio.sleep(max(0,start+i/32000-time.monotonic()))
                await ws.send(pcm[i:i+3200])
            await ws.send('{"type":"stop"}')
        async def recv():
            async for raw in ws:
                e=json.loads(raw)
                if e['type']=='error':raise AssertionError(e)
                if e['type']=='segment':
                    t=time.monotonic()-start
                    if e['status']=='draft' and e['partial']:
                        drafts.setdefault(e['segment_id'],t)
                        updates.append((t,e['segment_id'],e['partial']))
                    elif e['status']=='pending':pending.add(e['segment_id'])
                    elif e['status']!='draft':
                        live[e['segment_id']]=(t,e)
                        print(f"{e['start']:4.0f}–{e['end']:4.0f}s output at {t:5.1f}s: {e['status']}: {e['text'][:70]}",flush=True)
                if e['type']=='progress':limits.append(e['pending_seconds'])
                if e['type']=='completed':return e
            raise AssertionError('No completed event')
        _,item=await asyncio.wait_for(asyncio.gather(send(),recv()),180)
        assert item['capture_complete'] and item['received_seconds']==item['processed_seconds']==item['reviewed_seconds']==duration
        assert len(live)==12 and item['review_failed']==0, item
        for i in range(4,8):
            t,e=live[i];assert e['text'] and t<e['end']+12,(t,e)
        assert sum(bool(e['text']) for _,e in live.values())>=11
        assert len(drafts)>=10,drafts
        assert min(drafts.values())<2.0,drafts
        assert all(drafts[i]<i*5+3.0 for i in range(4,8)),drafts
        assert len(pending)==12,pending
        print('First text:',round(min(drafts.values()),2),'seconds; live update count:',len(updates),'first updates 20–40s:',{i:round(drafts[i],2) for i in range(4,8)},flush=True)
        assert item['words'][-1]['end']>55
        saved=(await h.get('/api/v1/transcriptions/'+item['id'])).json()
        assert saved['capture_complete'] and saved['model_artifact']=='en-ru-uk.tzf'
        await h.delete('/api/v1/transcriptions/'+item['id'])
        print(f"PASS: {duration:.0f}s in real time, {len(live)} final sections, {len(drafts)} previews, 20–40s all recognized before deadline, maximum pending {max(limits):.1f}s",flush=True)
asyncio.run(main())
