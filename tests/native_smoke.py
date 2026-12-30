"""Optional real Tamil audio fixture check. TAMIL_WAV is a local speech recording."""
from pathlib import Path
import os, sys, subprocess
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.models import Models
from backend.recognition import Stream, transcribe_file, word_text
from backend.store import Store
from backend.registry import Registry
from backend import catalog as cat, config as c
reg=Registry(Store(c.DB));reg.init();cat.configure(reg)
GROUPS,CATALOG,FILES=cat.GROUPS,cat.CATALOG,cat.FILES
m=Models(); pcm=subprocess.check_output(['ffmpeg','-v','error','-i',os.environ['TAMIL_WAV'],'-ar','16000','-ac','1','-f','s16le','-'])
try:
    detected,p=m.detect(pcm); assert detected=='ta'; print('Tamil detection',detected,p)
    language,probability,words=transcribe_file(m,pcm,'auto'); assert language=='ta' and words; print('Tamil file',word_text(words))
    s=Stream(m,'auto'); types=set()
    try:
        for i in range(0,len(pcm),3200):
            for e in s.push(pcm[i:i+3200]): types.add(e['type'])
        for e in s.finish(): types.add(e['type'])
        assert s.language=='ta' and {'language','final','partial'}<=types and s.words
        print('Tamil streaming',word_text(s.words),types)
        try: m.unload('ta'); raise AssertionError('Busy model unload should be rejected')
        except ValueError: print('Busy model unload rejected')
    finally: s.close()
    m.unload('ta'); assert not next(x for x in m.list() if x['id']=='ta')['loaded']; print('Native assertions passed')
finally: m.close()
