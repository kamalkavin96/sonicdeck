"""Evaluate a user-supplied spoken recording against a human reference.
No download or external API. Requires running SonicDeck, ffmpeg, websockets.
Set APP_API_KEY; optional TEST_BASE_URL (default local).
"""
import argparse,asyncio,json,os,subprocess,time,unicodedata
from pathlib import Path
import websockets

def normalize(text):
    return ' '.join(''.join(c if unicodedata.category(c)[0] in 'LMN' else ' '
                            for c in unicodedata.normalize('NFC',text).casefold()).split())

def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        new=[i]
        for j,y in enumerate(b,1):new.append(min(new[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=new
    return row[-1]

def metrics(reference,text):
    ref=normalize(reference);hyp=normalize(text)
    return dict(wer=distance(ref.split(),hyp.split())/max(1,len(ref.split())),
                cer=distance(ref.replace(' ',''),hyp.replace(' ',''))/max(1,len(ref.replace(' ',''))))

async def main(a):
    pcm=subprocess.check_output(['ffmpeg','-v','error','-i',a.audio,'-f','s16le','-ac','1','-ar','16000','-'])
    ref=Path(a.reference).read_text(encoding='utf-8')
    if not normalize(ref) or not pcm:raise ValueError('Use a nonempty recording and human reference')
    key=os.environ['APP_API_KEY'];base=os.getenv('TEST_BASE_URL','http://127.0.0.1:7860')
    async with websockets.connect(base.replace('http','ws',1)+'/api/v1/ws/transcribe',
            additional_headers={'X-API-Key':key},max_size=32*1024*1024,proxy=None) as ws:
        await ws.send(json.dumps(dict(type='start',protocol=2,language=a.language,model_id=a.model,
             review=True,review_model_id=a.review_model,sample_rate=16000,channels=1,encoding='pcm_s16le')))
        ready=json.loads(await ws.recv())
        if ready['type']!='ready':raise RuntimeError(ready)
        begin=time.monotonic();draft={};first=None
        async def send():
            for i in range(0,len(pcm),3200):
                if not a.burst:await asyncio.sleep(max(0,begin+i/32000-time.monotonic()))
                await ws.send(pcm[i:i+3200])
            await ws.send('{"type":"stop"}')
        async def receive():
            nonlocal first
            async for raw in ws:
                e=json.loads(raw)
                if e['type']=='error':raise RuntimeError(e)
                if e['type']=='segment':
                    if e['status']=='draft' and e.get('partial') and first is None:first=time.monotonic()-begin
                    if e['status']=='pending':draft[e['segment_id']]=e['text']
                if e['type']=='completed':return e
            raise RuntimeError('Incomplete result')
        _,item=await asyncio.gather(send(),receive())
    if not item['capture_complete'] or abs(item['received_seconds']-len(pcm)/32000)>.001:
        raise RuntimeError('Audio coverage incomplete; metrics not comparable')
    result=dict(first_partial_seconds=first,raw_draft=metrics(ref,' '.join(draft[k] for k in sorted(draft))),
                corrected=metrics(ref,item['text']),received_seconds=item['received_seconds'],
                primary_model=item.get('model_artifact'),review_model=item.get('review_model_artifact'),
                review_failures=item.get('review_failed'),multilingual_failures=item.get('multilingual_failures'))
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if a.output:Path(a.output).write_text(item['text'],encoding='utf-8')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--audio',required=True);p.add_argument('--reference',required=True);p.add_argument('--language',default='ta')
    p.add_argument('--model',default='ta');p.add_argument('--review-model');p.add_argument('--output')
    p.add_argument('--burst',action='store_true',help='Send faster than real time (not a latency benchmark)')
    asyncio.run(main(p.parse_args()))
