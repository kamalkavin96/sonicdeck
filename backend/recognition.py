from contextlib import ExitStack

def word_text(words):
    result=''
    for w in words:
        t=w.get('text','')
        if not t: continue
        result += ('' if not result or w.get('join') or t.startswith(('\n',' ','.',',','!','?',':',';')) else ' ') + t
    return result.strip()

class Stream:
    def __init__(self,models,language,model_id=None,build_transcript=True):
        self.build_transcript=build_transcript; self.models=models; self.language=language; self.model_id=model_id; self.buffer=bytearray(); self.words=[]; self.partial=[]; self.stack=ExitStack(); self.rec=None; self.seconds=0; self.resolved_model_id=None
        if language!='auto': self.open(language)
    def open(self,lang):
        m,self.resolved_model_id=self.stack.enter_context(self.models.lease_resolved(lang,self.model_id))
        try: self.rec=self.models.engine().session(m,lang)
        except BaseException: self.stack.close(); raise
        self.stack.callback(self.rec.close); self.language=lang
    def events(self,events):
        result=[]
        for e in events:
            kind=e['type']
            if kind=='commit':
                self.words.extend(e['words']); self.partial=[]
                result.append(dict(type='final',words=e['words'],text=word_text(e['words']),transcript=word_text(self.words) if self.build_transcript else ''))
            elif kind=='replace':
                self.words=e['words']; self.partial=[]; result.append(dict(type='replace',words=self.words,transcript=word_text(self.words) if self.build_transcript else ''))
            elif kind=='partial':
                self.partial=e.get('open',[])+e.get('tail',[])
                result.append(dict(type='partial',words=self.partial,text=word_text(self.partial),transcript=word_text(self.words) if self.build_transcript else ''))
            elif kind=='eou': result.append(e)
        return result
    def identify(self,force=False):
        if not force and len(self.buffer)<32000*3: return []
        candidates=self.models.model_languages(self.model_id) if self.model_id else None
        lang,p=self.models.detect(bytes(self.buffer),candidates) if self.buffer else (None,None)
        if not lang and not force and len(self.buffer)<32000*12: return []
        if not lang: lang=self.models.fallback_language(candidates) # explicit fallback if no speech
        self.open(lang); audio=bytes(self.buffer); self.buffer.clear()
        return [dict(type='language',language=lang,confidence=p,fallback=p is None)]+self.events(self.rec.push(audio)) if audio else [dict(type='language',language=lang,confidence=p,fallback=p is None)]
    def push(self,pcm):
        self.seconds+=len(pcm)/32000
        if self.rec is None:
            before=len(self.buffer); self.buffer.extend(pcm)
            if len(self.buffer)//96000 > before//96000: return self.identify()
            return []
        return self.events(self.rec.push(pcm))
    def finish(self):
        events=self.identify(True) if self.rec is None else []
        return events+self.events(self.rec.finish())
    def close(self): self.stack.close()

def transcribe_file(models,pcm,language,model_id=None,return_model=False):
    probability=None
    if language=='auto':
        candidates=models.model_languages(model_id) if model_id else None
        language,probability=models.detect(pcm[:32000*60],candidates); language=language or models.fallback_language(candidates)
    with models.lease_resolved(language,model_id) as (p,actual_model):
        rec=models.engine().file(p,language)
        try:
            words=[]
            for i in range(0,len(pcm),32000): words.extend(rec.push(pcm[i:i+32000]))
            words.extend(rec.finish())
        finally: rec.close()
    return (language,probability,words,actual_model) if return_model else (language,probability,words)
