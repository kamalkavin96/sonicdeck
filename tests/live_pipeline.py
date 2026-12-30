"""Deterministic short-window coverage, overlap, recovery and duration limit."""
import asyncio,tempfile
from contextlib import contextmanager
from pathlib import Path
from backend import live
RATE=live.RATE
class Models:
    @contextmanager
    def lease_resolved(self,lang,id):yield object(),id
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
            if start==19 and not stream:raise ValueError('simulated decoder failure at 20 seconds')
            if start==29:return [] # audible but unrecognized section
            return [dict(text='word-'+str(start+n),start=n+.3,end=n+1.1) for n in range(seconds)]
        p._decode=decode
        await p.init();task=asyncio.create_task(p.draft())
        pcm=b''.join((1000+n).to_bytes(2,'little',signed=True)*(RATE//2) for n in range(45))
        for i in range(0,len(pcm),3200):assert p.spool.append(pcm[i:i+3200])
        assert not p.spool.append(b'\0\0')
        p.spool.finish();await asyncio.wait_for(task,10)
        assert p.processed==p.reviewed==len(pcm)
        assert p.spool.read(0,len(pcm))==pcm
        assert len(p.drafts)==9 and all(p.end_times[i]==(i+1)*5 for i in range(9))
        assert p.review_failed==1 and p.gaps==1 and p.rescued==1
        assert p.states[6]=='unrecognized' and len(p.drafts[4])==5
        assert [int(w['text'].split('-')[1]) for w in p.words()]==[i for i in range(45) if not 30<=i<35]
        assert (19,26,True) in reads and (29,36,True) in reads
        await p.close();assert not list(Path(tmp).iterdir())
    print('PASS: exact PCM, nine 5s windows, retry at 20s, visible gap at 30s, no skip, limit and cleanup')
asyncio.run(main())
