import argparse
from .models import Models
from .store import Store
from .registry import Registry
from . import catalog as cat, config as c
reg=Registry(Store(c.DB)); reg.init();cat.configure(reg)
CATALOG,GROUPS=cat.CATALOG,cat.GROUPS
p=argparse.ArgumentParser(); p.add_argument('action',choices=['download','verify']); p.add_argument('languages',nargs='+',choices=sorted(set(CATALOG)|set(GROUPS))); a=p.parse_args()
m=Models()
for lang in a.languages:
    if a.action=='download': m.download(lang)
    else: m.load(lang)
    print(lang,a.action,'OK')
m.close()
