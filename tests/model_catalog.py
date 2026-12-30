"""Run with the built native library and existing English/Tamil models.
Pass --download-hindi to test another verified official package (about 32 MB).
"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.models import Models
from backend.store import Store
from backend.registry import Registry
from backend import catalog as cat, config as c
reg=Registry(Store(c.DB));reg.init();cat.configure(reg)
GROUPS,CATALOG,FILES=cat.GROUPS,cat.CATALOG,cat.FILES
m=Models()
assert len(GROUPS)==39 and len(CATALOG)==74
assert all(g['file'] in FILES for g in GROUPS.values())
try:
    m.load('ta')
    with m.lease('ta') as a, m.lease('te') as b:
        assert a==b
        assert next(x for x in m.list() if x['id']=='ta')['active']==2
        try: m.unload('ta'); raise AssertionError('Busy package unload allowed')
        except ValueError: pass
    m.unload('ta')
    m.load('en'); assert m.file_exists('en'); m.verify('en')
    assert next(x for x in m.list() if x['id']=='en')['loaded']
    if '--download-hindi' in sys.argv:
        m.download('hi'); m.load('hi')
        with m.lease('mr', 'hi') as p: assert p==m.loaded['hi']
        assert {'hi','mr','ur'} <= set(m.actual_languages['hi'])
        m.verify('hi'); m.unload('hi')
    print('Catalog, shared model ownership, native load, and verify checks passed')
finally: m.close()
