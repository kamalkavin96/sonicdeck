"""Fusion invariants and optional reviewer API contracts; no Whisper weights required."""
import asyncio,tempfile
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
from backend.quality import fuse,dedup,token
from backend.providers import Providers
from backend.store import Store

def w(text,a,b,p=None):
    return dict(text=text,start=a,end=b,**({'probability':p} if p is not None else {}))
def texts(words):return [x['text'] for x in words]

# Missing interior words restored only when second native pass agrees.
draft=[w('நான்',0,.4),w('செய்தேன்',1.2,1.8)]
candidate=[draft[0],w('வேலை',.5,1.1),draft[1]]
assert texts(fuse(draft,candidate,candidate))==texts(candidate)
assert texts(fuse(draft,candidate))==texts(draft)
# A shorter re-decode cannot erase a previously recognized word.
assert texts(fuse(candidate,draft,draft))==texts(candidate)
# High-confidence English replacement in a Tamil utterance; no fabricated translation.
mixed=[draft[0],w(' deployment',.5,1.1,.96),draft[1]]
ta=[draft[0],w('டிப்ளாய்மெண்ட்',.5,1.1),draft[1]]
assert texts(fuse(ta,mixed,multilingual=True))==texts(mixed)
mixed[1]['probability']=.2
assert texts(fuse(ta,mixed,multilingual=True))==texts(ta)
# Conflicting native substitutions require a second result, not just more words.
assert texts(fuse(ta,candidate,[]))==texts(ta)
assert texts(fuse(ta,candidate,candidate))==texts(candidate)
# Same timed word from an overlap deduplicates; genuine repetition survives.
assert len(dedup([w('yes',4.95,5.2),w('yes',5.31,5.6)],[w('yes',4.91,5.19)]))==1
assert token(w('தமிழ்',0,.4))=='தமிழ்'
# Confirm model lease pins runtime, multilingual task is transcribe, not translate,
# and low quality segments are excluded. This is a mock, not real Whisper inference.
class Fake:
    supported_languages=['en','ta']
    def transcribe(self,audio,*,multilingual,**kw):
        assert multilingual is True and kw['task']=='transcribe' and kw['language'] is None
        assert kw['vad_filter'] is False and kw['word_timestamps'] is True
        good=SimpleNamespace(avg_logprob=-.2,compression_ratio=1,no_speech_prob=.1,words=[SimpleNamespace(word=' hello',start=.1,end=.5,probability=.95)])
        bad=SimpleNamespace(avg_logprob=-2,compression_ratio=1,no_speech_prob=.1,words=[SimpleNamespace(word='wrong',start=.6,end=.9,probability=.95)])
        return iter([good,bad]),None
class FakeProviders(Providers):
    def __init__(self):self.active=0
    def installed(self,id):return id=='small'
    def require(self):pass
    @contextmanager
    def lease(self,id):
        self.active+=1
        try:yield Fake()
        finally:self.active-=1
p=FakeProviders()
with p.mixed_reviewer('small') as decode:
    assert p.active==1 and texts(decode(b'\0'*32000))==[' hello']
assert p.active==0
try:
    with p.mixed_reviewer('missing'):pass
except ValueError:pass
else:raise AssertionError('Uninstalled model accepted')
# Verify additive DB schema and historical provenance (including cascade).
with tempfile.TemporaryDirectory() as tmp:
    store=Store('sqlite:///'+str(Path(tmp)/'test.db'));store.init();store.init()
    item=dict(id='a',language='ta',source='live',seconds=2,text='தமிழ் hello',words=mixed,
              model_id='ta',model_name='TinyASR Tamil',model_artifact='ta-te-kn-ml.tzf',
              review_model_id='small',review_model_name='Whisper Small',review_model_artifact='Systran/faster-whisper-small',
              multilingual_sections=1,multilingual_failures=0)
    store.record(item)
    row=store.get('a');assert row['model_artifact']=='ta-te-kn-ml.tzf' and row['review_model_id']=='small'
    assert store.history_page()['items'][0]['review_model_name']=='Whisper Small'
    assert store.delete('a')==1
    with store.conn() as db:assert db.execute('SELECT COUNT(*) FROM transcript_correction').fetchone()[0]==0
print('PASS: Tamil/English fusion, uncertain correction retention, overlap vs repetition, mocked runtime contract, SQLite provenance/cascade')
