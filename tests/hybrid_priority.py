"""The optional reviewer runs once per usable section; failure falls back to native."""
import asyncio,tempfile
from backend import live

async def main():
    with tempfile.TemporaryDirectory() as tmp:
        calls=[];messages=[]
        def reviewer(pcm):
            calls.append('whisper')
            if len(calls)>1:raise RuntimeError('mock reviewer unavailable')
            return [dict(text='English',start=.4,end=.8,probability=.97)]
        async def send(m):messages.append(m)
        p=live.RollingLive(None,None,'ta','ta',send,{},tmp,10,live.ReviewSlots(),2,True,reviewer)
        for i in range(10):p.spool.append(b'\x00\x20'*16000)
        p.spool.finish();p.draft_done=True;p.processed=p.spool.size
        p.drafts={0:[dict(text='இங்கிலீஷ்',start=.4,end=.8)],1:[dict(text='தமிழ்',start=5.4,end=5.8)]}
        p.end_times={0:5,1:10}
        async def recognize(*a,**kw):
            calls.append('native');return [dict(text='தமிழ்',start=5.4,end=5.8)]
        p.recognize=recognize
        await p.review_audio()
        assert calls==['whisper','whisper','native'],calls
        assert p.drafts[0][0]['text']=='English' and p.drafts[1][0]['text']=='தமிழ்'
        assert p.multilingual_sections==1 and p.multilingual_failures==1
        await p.close()
    print('PASS hybrid priority, no redundant native passes, native fallback')
asyncio.run(main())
