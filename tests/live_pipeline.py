"""Deterministic audio integrity, bounded review windows, fallback and limits."""
import asyncio,tempfile,time
from pathlib import Path
from backend import live
RATE=live.RATE
def word(n):return dict(text='draft-'+str(n),start=n+.1,end=n+.9)
class FakeStream:
    def __init__(self,models,language,model_id,build):
        self.language=language;self.resolved_model_id=model_id;self.words=[];self.partial=[];self.data=bytearray()
    def push(self,pcm):
        time.sleep(.002);before=len(self.data)//RATE;self.data.extend(pcm)
        self.words.extend(word(n) for n in range(before,len(self.data)//RATE))
        return []
    def finish(self):return []
    def close(self):pass
class Registry:
    def provenance(self,id):return dict(model_id=id,model_name='test',model_artifact='test.tzf')
async def main():
    orig=(live.Stream,live.transcribe_file)
    live.Stream=FakeStream
    windows=[]
    def review(models,pcm,language,id,actual):
        start=int.from_bytes(pcm[:2],'little',signed=True)
        seconds=len(pcm)//RATE
        assert pcm==b''.join(n.to_bytes(2,'little',signed=True)*(RATE//2) for n in range(start,start+seconds))
        windows.append((start,start+seconds))
        if start==17:raise ValueError('simulated review error')
        return language,None,[dict(text='corrected-'+str(start+n),start=n+.1,end=n+.9) for n in range(seconds)],id
    live.transcribe_file=review
    try:
        with tempfile.TemporaryDirectory() as tmp:
            messages=[]
            async def send(m):messages.append(m)
            p=live.RollingLive(None,Registry(),'en','en',send,{},tmp,45,live.ReviewSlots(),2,True)
            await p.init()
            draft=asyncio.create_task(p.draft());review_task=asyncio.create_task(p.review_audio())
            pcm=b''.join(n.to_bytes(2,'little',signed=True)*(RATE//2) for n in range(45))
            for i in range(0,len(pcm),3200):assert p.spool.append(pcm[i:i+3200])
            assert p.spool.append(b'\0\0') is False
            p.spool.finish()
            await asyncio.wait_for(asyncio.gather(draft,review_task),20)
            assert bytes(p.stream.data)==pcm
            assert windows==[(0,23),(17,43),(37,45)],windows
            assert p.processed==p.reviewed==len(pcm)
            assert p.review_failed==1
            words=p.words();assert len(words)==45 and [int(x['text'].split('-')[1]) for x in words]==list(range(45))
            assert words[19]['text']=='corrected-19' and words[20]['text']=='draft-20' and words[40]['text']=='corrected-40'
            for i in range(3):
                rows=[m for m in messages if m['type']=='segment' and m['segment_id']==i]
                assert rows[-1]['status']==('retained' if i==1 else 'reviewed')
            await p.close()
            assert not list(Path(tmp).iterdir())
        print('PASS: exact byte-order, 45s with 3 overlapping reviews, failed-review draft retention, duration limit, cleanup')
    finally:live.Stream,live.transcribe_file=orig
if __name__=='__main__':asyncio.run(main())
