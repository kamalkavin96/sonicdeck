"""Immediate native drafts with bounded rolling sessions and deferred correction."""
import asyncio, logging, tempfile, time, math
import numpy as np
from .recognition import word_text
from .quality import fuse, dedup, token

log=logging.getLogger(__name__)
RATE=32000  # 16 kHz, mono s16le bytes/sec
WINDOW=5
CONTEXT=2
BATCH=RATE//5  # 200ms, five native 40ms frames
CORE_BYTES=WINDOW*RATE
CTX_BYTES=CONTEXT*RATE
class ReviewSlots:
    # Bound secondary work across sessions; capture and draft do not acquire it.
    def __init__(self):self.sem=asyncio.Semaphore(1)

def midpoint(w):return (float(w['start'])+float(w['end']))/2
def offset_words(words,offset):
    return [dict(w,start=round(w['start']+offset,3),end=round(w['end']+offset,3)) for w in words]
def own(words,start,end,last=False):
    limit=end+.08 if last else end
    return [w for w in words if start<=midpoint(w)<limit]
def rms_db(pcm):
    if not pcm:return -120
    a=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768
    return round(20*math.log10(max(1e-6,float(np.sqrt(np.mean(a*a))))),1)
def prefer_draft(draft,corrected):
    return bool(draft) and (not corrected or len(corrected)+2<len(draft)*.8)

class Spool:
    def __init__(self,directory,max_seconds):
        self.writer=tempfile.TemporaryFile(mode='w+b',buffering=0,dir=directory,prefix='sonicdeck-live-')
        self.size=0;self.limit=int(max_seconds*RATE);self.eof=False;self.paused=False;self.changed=asyncio.Event()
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
    def __init__(self,models,registry,language,model_id,send,session,directory,max_seconds,slots,protocol=1,review=True,reviewer=None,review_meta=None):
        self.models=models;self.registry=registry;self.language=language;self.model_id=model_id
        self.send=send;self.session=session;self.spool=Spool(directory,max_seconds)
        self.reviewer=reviewer;self.review_meta=review_meta or {};self.multilingual_sections=0;self.multilingual_failures=0
        self.protocol=protocol;self.review=review;self.processed=0;self.reviewed=0;self.slots=slots;self.draft_done=False
        self.review_failed=0;self.retained=0;self.gaps=0;self.rescued=0;self.preview_until=0
        self.drafts={};self.provisional={};self.states={};self.end_times={};self.sent={}
        self.resolved_model_id=None;self.lease=None;self.pointer=None
        self.last_progress=0;self.confidence=None;self.fallback=False
    @property
    def meta(self):return (self.registry.provenance(self.resolved_model_id) if self.resolved_model_id else {}) | self.review_meta
    def progress_data(self):
        return dict(received_seconds=round(self.spool.size/RATE,3),processed_seconds=round(self.processed/RATE,3),
                    reviewed_seconds=round(self.reviewed/RATE,3),review_failed=self.review_failed,retained_segments=self.retained,
                    pending_seconds=round(max(0,self.spool.size-self.processed)/RATE,3),review_enabled=self.review,
                    recognition_gaps=self.gaps,rescued_segments=self.rescued,multilingual_sections=self.multilingual_sections,multilingual_failures=self.multilingual_failures,preview_seconds=round(self.preview_until/RATE,3))
    async def progress(self,force=False):
        now=time.monotonic()
        if not force and now-self.last_progress<.5:return
        self.last_progress=now;info=self.progress_data();self.session.update(info,seconds=info['received_seconds'])
        await self.send(dict(type='progress',**info))
    def words(self):
        return [w for idx in sorted(self.drafts) for w in self.drafts[idx]]
    async def publish(self,idx,final=False,correction=False):
        words=self.drafts.get(idx,[]);partial=self.provisional.get(idx,[])
        status=self.states.get(idx,'draft');end=self.end_times.get(idx,idx*WINDOW)
        if self.protocol>=2:
            message=dict(type='segment',segment_id=idx,start=idx*WINDOW,end=end,text=word_text(words),
                         partial=word_text(partial),status=status)
            key=(message['text'],message['partial'],status,end if status!='draft' else None)
            if self.sent.get(idx)!=key:self.sent[idx]=key;await self.send(message)
        else:
            all_words=self.words()
            if correction:
                await self.send(dict(type='replace',words=all_words,text=word_text(all_words),transcript=word_text(all_words)))
            else:
                await self.send(dict(type='final' if final else 'partial',words=words if final else partial,text=word_text(words if final else partial),transcript=word_text(all_words)))
    def _open(self,lang):
        lease=self.models.lease_resolved(lang,self.model_id)
        p,group=lease.__enter__()
        self.lease=lease;self.pointer=p;self.resolved_model_id=group;self.language=lang
    async def init(self):
        if self.language!='auto':
            await asyncio.to_thread(self._open,self.language);self.session.update(self.meta)
    async def identify(self):
        if self.resolved_model_id:return
        candidates=self.models.model_languages(self.model_id) if self.model_id else None
        for seconds in (3,6,9,12):
            await self.spool.wait(lambda:self.spool.eof or self.spool.size>=seconds*RATE)
            pcm=self.spool.read(0,min(self.spool.size,seconds*RATE))
            lang,p=await asyncio.to_thread(self.models.detect,pcm,candidates) if pcm else (None,None)
            if lang or self.spool.eof or seconds==12:
                if not lang:lang=self.models.fallback_language(candidates)
                await asyncio.to_thread(self._open,lang)
                self.confidence=p;self.fallback=p is None;self.session.update(self.meta,language=lang)
                await self.send(dict(type='language',language=lang,confidence=p,fallback=p is None,**self.meta))
                break
    def _decode(self,pcm,beam,stream=False):
        engine=self.models.engine()
        rec=engine.session(self.pointer,self.language,beam=beam,low_cpu=True) if stream else engine.file(self.pointer,self.language,beam=beam)
        words=[];partial=[]
        try:
            if not stream:
                # All the supplied context is visible to the full-context decoder.
                return rec.push(pcm)+rec.finish()
            # Short, freshly initialized streaming fallback. No 20-second state.
            for i in range(0,len(pcm),RATE):
                for e in rec.push(pcm[i:i+RATE]):
                    if e['type']=='commit':words.extend(e['words']);partial=[]
                    elif e['type']=='replace':words=e['words'];partial=[]
                    elif e['type']=='partial':partial=e.get('open',[])+e.get('tail',[])
            last_draft=words+partial
            for e in rec.finish():
                if e['type']=='commit':words.extend(e['words'])
                elif e['type']=='replace':words=e['words']
            return last_draft if prefer_draft(last_draft,words) else words
        finally:rec.close()
    async def recognize(self,start,end,context_end,beam,stream=False,left=CTX_BYTES):
        a=max(0,start-left);b=min(context_end,self.spool.size)
        pcm=self.spool.read(a,b)
        # Padding at the beginning gives VAD a moment to initialize. The native
        # decoder pads the tail itself. Offset words back onto the original clock.
        pad=RATE//5
        words=await asyncio.to_thread(self._decode,b'\0'*pad+pcm,beam,stream)
        absolute=offset_words(words,(a-pad)/RATE)
        return own(absolute,start/RATE,end/RATE,self.spool.eof and end==self.spool.size)
    async def draft(self):
        """Feed the native streaming decoder immediately; rotate at 5s, not 20s."""
        rec=None
        try:
            await self.identify()
            start=0;idx=0
            while True:
                await self.spool.wait(lambda:self.spool.eof or self.spool.size>start)
                if self.spool.eof and self.spool.size<=start:break
                origin=max(0,start-RATE)
                rec=await asyncio.to_thread(self.models.engine().session,self.pointer,self.language,1,False)
                commits=[];tail=[]
                def consume(events):
                    nonlocal commits,tail
                    for e in events:
                        if e['type']=='commit':commits.extend(e['words']);tail=[]
                        elif e['type']=='replace':commits=list(e['words']);tail=[]
                        elif e['type']=='partial':tail=e.get('open',[])+e.get('tail',[])
                def current(end,last=False):
                    return own(offset_words(commits+tail,origin/RATE),start/RATE,end/RATE,last)
                try:
                    if origin<start:consume(await asyncio.to_thread(rec.push,self.spool.read(origin,start)))
                    cursor=start
                    while cursor<start+CORE_BYTES:
                        await self.spool.wait(lambda:self.spool.eof or (self.spool.paused and self.spool.size>cursor) or self.spool.size>=min(cursor+BATCH,start+CORE_BYTES))
                        end=min(self.spool.size,start+CORE_BYTES,cursor+(RATE if self.spool.size-cursor>RATE*2 else BATCH))
                        if end<=cursor:break
                        consume(await asyncio.to_thread(rec.push,self.spool.read(cursor,end)))
                        cursor=end;self.processed=cursor;self.preview_until=cursor;self.spool.changed.set()
                        visible=current(cursor,self.spool.eof and cursor==self.spool.size)
                        if visible:
                            self.provisional[idx]=visible;self.end_times[idx]=cursor/RATE
                            await self.publish(idx)
                        await self.progress()
                    visible=current(cursor,True) or self.provisional.get(idx,[])
                    consume(await asyncio.to_thread(rec.finish))
                    finished=current(cursor,True)
                    # A terminal native pass can drop an already visible tail.
                    finished=fuse(visible,finished,finished) if visible else finished
                finally:
                    await asyncio.to_thread(rec.close);rec=None
                level=rms_db(self.spool.read(start,cursor))
                if not self.review:finished=dedup(finished,self.drafts.get(idx-1,[]))
                self.drafts[idx]=finished;self.provisional.pop(idx,None);self.end_times[idx]=cursor/RATE
                if self.review:self.states[idx]='pending'
                elif finished:self.states[idx]='final'
                elif level>-52:self.states[idx]='unrecognized';self.gaps+=1
                else:self.states[idx]='quiet'
                await self.publish(idx,True);self.spool.changed.set();await self.progress(True)
                start=cursor;idx+=1
                if self.spool.eof and start>=self.spool.size:break
        finally:
            if rec:await asyncio.to_thread(rec.close)
            self.draft_done=True;self.spool.changed.set()
    async def review_audio(self):
        """Correct only finished sections; native handles are independent."""
        if not self.review:return
        idx=0
        while True:
            await self.spool.wait(lambda:idx in self.drafts or self.draft_done)
            if idx not in self.drafts:break
            start=idx*CORE_BYTES;end=round(self.end_times[idx]*RATE)
            # Let live audio get ahead by two seconds of context, then review.
            # Skip starting another correction if the live decoder is backed up.
            while True:
                await self.spool.wait(lambda:self.draft_done or ((self.spool.size>=end+CTX_BYTES or self.spool.paused) and self.spool.size-self.processed<=RATE//2))
                async with self.slots.sem:
                    if not self.draft_done and self.spool.size-self.processed>RATE//2:continue
                    level=rms_db(self.spool.read(start,end));draft=list(self.drafts[idx]);status='reviewed'
                    corrected=draft;used_mixed=False
                    if self.reviewer and level>-52:
                        try:
                            a=max(0,start-CTX_BYTES);b=min(self.spool.size,end+CTX_BYTES)
                            mixed=await asyncio.to_thread(self.reviewer,self.spool.read(a,b))
                            mixed=own(offset_words(mixed,a/RATE),start/RATE,end/RATE,self.spool.eof and end==self.spool.size)
                            from .quality import confident
                            if any(confident(w) for w in mixed):
                                updated=fuse(draft,mixed,multilingual=True)
                                if updated!=draft:self.multilingual_sections+=1
                                corrected=updated;used_mixed=True
                        except Exception:
                            log.exception('Multilingual correction failed; falling back to native')
                            self.multilingual_failures+=1
                    if not used_mixed:
                        try:
                            candidate=await self.recognize(start,end,min(self.spool.size,end+CTX_BYTES),4)
                            confirm=[]
                            if draft and candidate and [token(w) for w in draft]!=[token(w) for w in candidate]:
                                confirm=await self.recognize(start,end,min(self.spool.size,end+CTX_BYTES),4,left=RATE)
                            corrected=fuse(draft,candidate,confirm)
                            if not corrected and level>-52:
                                recovered=await self.recognize(start,end,min(self.spool.size,end+CTX_BYTES),1,True)
                                if recovered:corrected=recovered;self.rescued+=1
                            if draft and corrected==draft and [token(w) for w in candidate]!=[token(w) for w in draft]:
                                status='retained';self.retained+=1
                        except Exception:
                            log.exception('Review failed for section %s; retaining the live draft',idx)
                            self.review_failed+=1;corrected=draft;status='retained';self.retained+=1
                    if not corrected and level>-52:status='unrecognized';self.gaps+=1
                    elif not corrected:status='quiet'
                    self.drafts[idx]=dedup(corrected,self.drafts.get(idx-1,[]));self.states[idx]=status;self.reviewed=end
                    break
            await self.publish(idx,True,True);await self.progress(True);idx+=1
    async def reconcile(self):pass
    async def close(self):
        if self.lease:await asyncio.to_thread(self.lease.__exit__,None,None,None)
        self.spool.close()
