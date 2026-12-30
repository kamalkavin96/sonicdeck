"""Receive independent of inference; disk-backed audio, rolling draft and full-context review.

A session's PCM is temporary (no raw-audio retention). Two readers consume the same
ordered sample stream, one for live hints and one for bounded overlapping review.
"""
import asyncio, logging, tempfile, time
from .recognition import Stream, transcribe_file, word_text

log=logging.getLogger(__name__)
RATE=32000  # 16 kHz, mono s16le bytes/sec
WINDOW=20
CONTEXT=3
DRAFT_BATCH=RATE//4
# One extra native decoding pass globally; avoid saturating the machine with reviews.
# Created lazily per event loop by FastAPI lifespan.
class ReviewSlots:
    def __init__(self):self.sem=asyncio.Semaphore(1)

def midpoint(w):return (float(w['start'])+float(w['end']))/2
def window_index(w):return max(0,int(midpoint(w)//WINDOW))
def offset_words(words,offset):
    return [dict(w,start=round(w['start']+offset,3),end=round(w['end']+offset,3)) for w in words]
def own(words,start,end,last=False):
    return [w for w in words if start<=midpoint(w)<end or (last and start<=midpoint(w)<=end)]
def prefer_draft(draft,corrected):
    return bool(draft) and (not corrected or len(corrected)+2<len(draft)*.8)
def final_window(words,start,end):
    # Native timestamps may be rounded to the last frame; keep speech near EOF.
    return [w for w in words if midpoint(w)>=start and midpoint(w)<=end+.08]

class Spool:
    def __init__(self,directory,max_seconds):
        self.writer=tempfile.TemporaryFile(mode='w+b',buffering=0,dir=directory,prefix='sonicdeck-live-')
        self.size=0;self.limit=int(max_seconds*RATE);self.eof=False;self.changed=asyncio.Event()
    def append(self,pcm):
        if self.eof:raise ValueError('Audio already ended')
        if len(pcm)>32000 or len(pcm)%2:raise ValueError('PCM frame must be even bytes and at most 32000 bytes')
        # Accept only complete samples and account for the exact accepted prefix at the limit.
        remaining=self.limit-self.size
        data=memoryview(pcm)[:remaining]
        self.writer.seek(self.size)
        try:
            while data:
                n=self.writer.write(data)
                if not n:raise OSError('Unable to spool audio')
                self.size+=n; data=data[n:]
        except OSError:
            self.size-=self.size%2;self.changed.set();raise
        self.changed.set()
        return len(pcm)<=remaining
    def finish(self):self.eof=True;self.changed.set()
    async def wait(self,predicate):
        while not predicate():
            self.changed.clear()
            if not predicate():await self.changed.wait()
    def read(self,start,end):
        # All spool access is synchronous on the owning asyncio loop; no shared seek race.
        self.writer.seek(start);data=self.writer.read(end-start)
        if len(data)!=end-start:raise IOError('Audio spool read was incomplete')
        return data
    def close(self):
        self.writer.close()

class RollingLive:
    def __init__(self,models,registry,language,model_id,send,session,directory,max_seconds,slots,protocol=1,review=True):
        self.models=models;self.registry=registry;self.language=language;self.model_id=model_id
        self.send=send;self.session=session;self.spool=Spool(directory,max_seconds)
        self.slots=slots;self.protocol=protocol;self.review=review
        self.stream=None;self.processed=0;self.reviewed=0;self.review_failed=0;self.retained=0
        self.draft_done=False;self.resolved=asyncio.Event();self.drafts={};self.provisional={};self.corrections={};self.review_status={}
        self.sent={};self.draft_cursor=0;self.last_progress=0;self.partial_text='';self.confidence=None;self.fallback=False
    @property
    def meta(self):return self.registry.provenance(self.stream.resolved_model_id) if self.stream and self.stream.resolved_model_id else {}
    def progress_data(self):
        return dict(received_seconds=round(self.spool.size/RATE,3),processed_seconds=round(self.processed/RATE,3),
                    reviewed_seconds=round(self.reviewed/RATE,3),review_failed=self.review_failed,retained_segments=self.retained,
                    pending_seconds=round(max(0,self.spool.size-self.processed)/RATE,3),review_enabled=self.review)
    async def progress(self,force=False):
        now=time.monotonic()
        if not force and now-self.last_progress<.5:return
        self.last_progress=now;info=self.progress_data();self.session.update(info,seconds=info['received_seconds'])
        await self.send(dict(type='progress',**info))
    def bucket(self,index):
        if index in self.corrections:return self.corrections[index][0],[],self.corrections[index][1]
        return self.drafts.get(index,[]),self.provisional.get(index,[]),self.review_status.get(index,'draft')
    def words(self):
        return [w for k in sorted(set(self.drafts)|set(self.corrections)) for w in self.bucket(k)[0]]
    async def publish(self,indices,kind='partial',event=None):
        if self.protocol>=2:
            for idx in sorted(indices):
                words,partial,status=self.bucket(idx)
                message=dict(type='segment',segment_id=idx,start=idx*WINDOW,end=min((idx+1)*WINDOW,self.spool.size/RATE),
                             text=word_text(words),partial=word_text(partial),status=status)
                # end advances every packet, but text need not be retransmitted on every frame.
                key=(message['text'],message['partial'],status)
                if self.sent.get(idx)!=key:
                    self.sent[idx]=key;await self.send(message)
        else:
            # Keep the documented v1 full-transcript semantics for existing clients.
            words=self.words()
            if kind=='partial':
                await self.send(dict(type='partial',text=word_text([w for k in sorted(self.provisional) if k not in self.corrections for w in self.provisional[k]]),transcript=word_text(words),words=(event or {}).get('words',[])))
            else:
                await self.send(dict(type=kind,text=word_text(words) if kind=='replace' else (event or {}).get('text',''),transcript=word_text(words),words=words if kind=='replace' else (event or {}).get('words',[])))
    async def init(self):
        self.stream=await asyncio.to_thread(Stream,self.models,self.language,self.model_id,False)
        if self.stream.resolved_model_id:self.resolved.set();self.session.update(self.meta)
    async def update_draft(self,events):
        changed=set(self.provisional)
        # Stream's replace event can rewrite the entire draft; rebuild buckets on that event.
        if any(e['type']=='replace' for e in events):
            changed.update(self.drafts);self.drafts={};self.draft_cursor=0
        for w in self.stream.words[self.draft_cursor:]:
            idx=window_index(w);self.drafts.setdefault(idx,[]).append(w);changed.add(idx)
        self.draft_cursor=len(self.stream.words);self.provisional={}
        for w in self.stream.partial:
            idx=window_index(w);self.provisional.setdefault(idx,[]).append(w);changed.add(idx)
        for e in events:
            if e['type']=='language':
                self.language=e['language'];self.confidence=e['confidence'];self.fallback=e['fallback']
                self.session.update(self.meta,language=self.language);self.resolved.set()
                await self.send(e|self.meta)
            elif e['type']=='eou':await self.send(e)
        if self.protocol>=2:
            await self.publish(changed)
        else:
            # One update per type per batch, not one full transcript per native sub-event.
            finals=[e for e in events if e['type'] in ('final','replace')]
            if finals:await self.publish(changed,'replace' if any(e['type']=='replace' for e in finals) else 'final',dict(words=[w for e in finals for w in e.get('words',[])],text=word_text([w for e in finals for w in e.get('words',[])])))
            if any(e['type']=='partial' for e in events):await self.publish(changed,'partial')
    async def draft(self):
        try:
            while True:
                await self.spool.wait(lambda:self.spool.size>self.processed or self.spool.eof)
                if self.processed==self.spool.size and self.spool.eof:break
                # Larger batches catch up faster; each API call still receives at most one second.
                available=self.spool.size-self.processed
                size=min(available,RATE if available>RATE*2 else DRAFT_BATCH)
                end=self.processed+size;pcm=self.spool.read(self.processed,end)
                events=await asyncio.to_thread(self.stream.push,pcm)
                self.processed=end
                await self.update_draft(events)
                self.spool.changed.set();await self.progress()
            events=await asyncio.to_thread(self.stream.finish)
            await self.update_draft(events)
        finally:
            self.draft_done=True;self.resolved.set();self.spool.changed.set()
    async def review_audio(self):
        if not self.review:return
        await self.resolved.wait()
        if not self.stream.resolved_model_id:return
        start=0
        while True:
            # Wait for context on the right; never cut off the accepted tail.
            await self.spool.wait(lambda:self.spool.eof or self.spool.size>=(start+WINDOW+CONTEXT)*RATE)
            total=self.spool.size
            if start*RATE>=total and self.spool.eof:break
            end=min(start+WINDOW,total/RATE)
            end_bytes=int(round(end*RATE))
            # Give the real-time draft priority if CPU is falling behind. Await the
            # draft past the window (or its final flush) before replacing a region.
            await self.spool.wait(lambda:self.draft_done or (self.processed>=min(total,end_bytes+CONTEXT*RATE) and self.spool.size-self.processed<=RATE*5))
            idx=start//WINDOW
            a=max(0,(start-CONTEXT)*RATE);b=min(self.spool.size,end_bytes+CONTEXT*RATE)
            if b%2:b-=1
            try:
                async with self.slots.sem:
                    pcm=self.spool.read(a,b)
                    _,_,words,actual=await asyncio.to_thread(transcribe_file,self.models,pcm,self.language,self.stream.resolved_model_id,True)
                if actual!=self.stream.resolved_model_id:raise RuntimeError('Review model changed')
                all_words=offset_words(words,a/RATE)
                corrected=final_window(all_words,start,end) if self.spool.eof and end_bytes==self.spool.size else own(all_words,start,end)
                draft=self.drafts.get(idx,[])
                # Do not replace substantial live speech with empty or drastically
                # shorter output. Keep the best available text when review is uncertain.
                if not corrected or prefer_draft(draft,corrected):
                    # Keep the draft mutable: late live commits may still arrive.
                    if draft:self.retained+=1;self.review_status[idx]='retained'
                    else:self.review_status[idx]='reviewed'
                else:self.corrections[idx]=(corrected,'reviewed')
            except Exception:
                log.exception('Background review failed for segment %s',idx)
                self.review_failed+=1;self.review_status[idx]='retained'
                # Leave the draft mutable until live decode completes.
            self.reviewed=end_bytes
            await self.publish({idx},'replace');await self.progress(True)
            start+=WINDOW
            if self.spool.eof and self.reviewed>=self.spool.size:break
    async def reconcile(self):
        # Native live commits can arrive later than background review (e.g. a
        # long utterance). Recheck against the complete draft before persistence.
        if not self.review and self.protocol>=2:
            for idx in self.drafts:self.review_status[idx]='final'
            await self.publish(set(self.drafts))
        for idx,(corrected,_) in list(self.corrections.items()):
            if prefer_draft(self.drafts.get(idx,[]),corrected):
                self.corrections.pop(idx);self.review_status[idx]='retained';self.retained+=1
                await self.publish({idx},'replace')
    async def close(self):
        if self.stream:await asyncio.to_thread(self.stream.close)
        self.spool.close()
