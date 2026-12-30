"""Short-window live ASR. Every accepted byte is scheduled independently of VAD.
No long-lived native stream or overlapping native decode jobs within one session.
"""
import asyncio, logging, tempfile, time, math
import numpy as np
from .recognition import word_text

log=logging.getLogger(__name__)
RATE=32000  # 16 kHz, mono s16le bytes/sec
WINDOW=5
CONTEXT=1
PREVIEW=2
CORE_BYTES=WINDOW*RATE
CTX_BYTES=CONTEXT*RATE
class ReviewSlots:
    # Retain existing app lifespan compatibility. Each session runs only one
    # native decoder job at a time; there is no competing review thread.
    def __init__(self):pass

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
        self.protocol=protocol;self.review=review;self.processed=0;self.reviewed=0
        self.review_failed=0;self.retained=0;self.gaps=0;self.rescued=0;self.preview_until=0
        self.drafts={};self.provisional={};self.states={};self.end_times={};self.sent={}
        self.resolved_model_id=None;self.lease=None;self.pointer=None
        self.last_progress=0;self.confidence=None;self.fallback=False
    @property
    def meta(self):return self.registry.provenance(self.resolved_model_id) if self.resolved_model_id else {}
    def progress_data(self):
        return dict(received_seconds=round(self.spool.size/RATE,3),processed_seconds=round(self.processed/RATE,3),
                    reviewed_seconds=round(self.reviewed/RATE,3),review_failed=self.review_failed,retained_segments=self.retained,
                    pending_seconds=round(max(0,self.spool.size-self.processed)/RATE,3),review_enabled=self.review,
                    recognition_gaps=self.gaps,rescued_segments=self.rescued,preview_seconds=round(self.preview_until/RATE,3))
    async def progress(self,force=False):
        now=time.monotonic()
        if not force and now-self.last_progress<.5:return
        self.last_progress=now;info=self.progress_data();self.session.update(info,seconds=info['received_seconds'])
        await self.send(dict(type='progress',**info))
    def words(self):
        return [w for idx in sorted(self.drafts) for w in self.drafts[idx]]
    async def publish(self,idx,final=False):
        words=self.drafts.get(idx,[]);partial=self.provisional.get(idx,[])
        status=self.states.get(idx,'draft');end=self.end_times.get(idx,idx*WINDOW)
        if self.protocol>=2:
            message=dict(type='segment',segment_id=idx,start=idx*WINDOW,end=end,text=word_text(words),
                         partial=word_text(partial),status=status)
            key=(message['text'],message['partial'],status,end)
            if self.sent.get(idx)!=key:self.sent[idx]=key;await self.send(message)
        else:
            all_words=self.words()
            await self.send(dict(type='final' if final else 'partial',words=words if final else partial,
                text=word_text(words if final else partial),transcript=word_text(all_words)))
            # Legacy consumers expect a replacement event when review is enabled.
            if final and self.review:
                await self.send(dict(type='replace',words=all_words,text=word_text(all_words),transcript=word_text(all_words)))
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
    async def recognize(self,start,end,context_end,beam,stream=False):
        a=max(0,start-CTX_BYTES);b=min(context_end,self.spool.size)
        pcm=self.spool.read(a,b)
        # Padding at the beginning gives VAD a moment to initialize. The native
        # decoder pads the tail itself. Offset words back onto the original clock.
        pad=RATE//5
        words=await asyncio.to_thread(self._decode,b'\0'*pad+pcm,beam,stream)
        absolute=offset_words(words,(a-pad)/RATE)
        return own(absolute,start/RATE,end/RATE,self.spool.eof and end==self.spool.size)
    async def draft(self):
        await self.identify()
        start=0;idx=0
        while True:
            previewed=False
            # Preview only when the next complete core isn't ready. Under load,
            # skip speculative work, not audio, and prioritize final coverage.
            while True:
                await self.spool.wait(lambda:self.spool.eof or self.spool.size>=start+CORE_BYTES+CTX_BYTES or (not previewed and self.spool.size>=start+PREVIEW*RATE))
                total=self.spool.size
                if self.spool.eof or total>=start+CORE_BYTES+CTX_BYTES:break
                previewed=True;end=min(total,start+PREVIEW*RATE)
                try:
                    draft=await self.recognize(start,end,end,1)
                    self.provisional[idx]=draft;self.end_times[idx]=end/RATE;self.preview_until=end
                    if draft:await self.publish(idx)
                except Exception:
                    log.warning('Preview decode failed for section %s; final decode still queued',idx,exc_info=True)
            total=self.spool.size
            if start>=total and self.spool.eof:break
            end=min(start+CORE_BYTES,total);b=min(total,end+CTX_BYTES)
            core=self.spool.read(start,end);level=rms_db(core);draft=self.provisional.get(idx,[])
            status='reviewed' if self.review else 'final'
            try:
                corrected=await self.recognize(start,end,b,4 if self.review else 1)
                # If a window is acoustically active but returns no words, retry
                # with a fresh native streaming session (the file VAD can miss
                # playback or soft speech). Never invent words or skip the core.
                if not corrected and level>-52:
                    recovered=await self.recognize(start,end,b,1,True)
                    if recovered:corrected=recovered;self.rescued+=1
                # Compare preview with its matching prefix, not the five-second
                # total. A good later tail must not obscure a missing prefix.
                prefix=[w for w in corrected if midpoint(w)<start/RATE+PREVIEW]
                if prefer_draft(draft,prefix):
                    cut=max((w['end'] for w in draft),default=start/RATE)
                    corrected=draft+[w for w in corrected if midpoint(w)>cut+.08]
                    status='retained';self.retained+=1
            except Exception:
                log.exception('Window decode failed for section %s',idx)
                self.review_failed+=1
                # Retry with a fresh streaming session before declaring a gap.
                try:corrected=await self.recognize(start,end,b,1,True);self.rescued+=bool(corrected)
                except Exception:corrected=[]
                if not corrected and draft:corrected=draft;status='retained';self.retained+=1
            if not corrected and level>-52:status='unrecognized';self.gaps+=1
            elif not corrected:status='quiet'
            self.drafts[idx]=corrected;self.provisional.pop(idx,None);self.states[idx]=status;self.end_times[idx]=end/RATE
            self.processed=end;self.preview_until=max(self.preview_until,end)
            if self.review:self.reviewed=end
            await self.publish(idx,True);await self.progress(True)
            start=end;idx+=1
            if self.spool.eof and start>=self.spool.size:break
    async def reconcile(self):pass
    async def close(self):
        if self.lease:await asyncio.to_thread(self.lease.__exit__,None,None,None)
        self.spool.close()
