"""Deterministic coverage, parallel correction, retention and duration limit."""
import asyncio,tempfile
from contextlib import contextmanager
from pathlib import Path
from backend import live
RATE=live.RATE
class Rec:
    def __init__(self):self.data=b''
    def push(self,pcm):
        self.data+=pcm
        words=[]
        for n in range(len(self.data)//RATE):
            value=int.from_bytes(self.data[n*RATE:n*RATE+2],'little',signed=True)-1000
            if not 30<=value<35:words.append(dict(text=f'word-{value}',start=n+.2,end=n+.8))
        return [dict(type='replace',words=words)]
    def finish(self):return []
    def close(self):pass
class Models:
    @contextmanager
    def lease_resolved(self,lang,id):yield object(),id
    def engine(self):return self
    def session(self,*args,**kwargs):return Rec()
class Registry:
    def provenance(self,id):return dict(model_id=id,model_name='test',model_artifact='test.tzf')
async def main():
    with tempfile.TemporaryDirectory() as tmp:
        messages=[];reads=[]
        async def send(m):messages.append(m)
        p=live.RollingLive(Models(),Registry(),'en','en',send,{},tmp,45,live.ReviewSlots(),2,True)
        def decode(pcm,beam,stream=False):
            assert pcm[:RATE//5]==b'\0'*(RATE//5)
            audio=pcm[RATE//5:];start=int.from_bytes(audio[:2],'little',signed=True)-1000
            seconds=len(audio)//RATE
            assert audio==b''.join((1000+n).to_bytes(2,'little',signed=True)*(RATE//2) for n in range(start,start+seconds))
            reads.append((start,start+seconds,stream))
            if start in (18,19):raise ValueError('simulated correction failure')
            if start in (28,29):return []
            return [dict(text=f'word-{start+n}',start=n+.4,end=n+1.0) for n in range(seconds)]
        p._decode=decode
        await p.init();task=asyncio.create_task(p.draft());review=asyncio.create_task(p.review_audio())
        pcm=b''.join((1000+n).to_bytes(2,'little',signed=True)*(RATE//2) for n in range(45))
        for i in range(0,len(pcm),3200):assert p.spool.append(pcm[i:i+3200])
        assert not p.spool.append(b'\0\0')
        p.spool.finish();await asyncio.wait_for(asyncio.gather(task,review),10)
        assert p.processed==p.reviewed==len(pcm)
        assert p.spool.read(0,len(pcm))==pcm
        assert len(p.drafts)==9 and all(p.end_times[i]==(i+1)*5 for i in range(9))
        assert p.review_failed==1 and p.gaps==1 and p.retained==1
        assert p.states[6]=='unrecognized' and p.states[4]=='retained'
        assert [int(w['text'].split('-')[1]) for w in p.words()]==[i for i in range(45) if not 30<=i<35]
        assert (28,37,True) in reads
        for i in range(9):
            events=[m for m in messages if m.get('segment_id')==i]
            assert any(m['status']=='pending' for m in events)
            assert events[-1]['status'] in ('reviewed','retained','unrecognized')
        assert any(m.get('status')=='draft' and m['partial'] for m in messages)
        await p.close();assert not list(Path(tmp).iterdir())
    print('PASS: exact PCM, nine rolling sessions, retained draft after correction error, visible recognition gap, limit and cleanup')
asyncio.run(main())
