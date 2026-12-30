"""Conservative timestamp-aware fusion. Never generates text: all tokens come from ASR."""
import math
import unicodedata
from difflib import SequenceMatcher

def token(w):
    # Preserve Tamil combining marks and digits, ignoring casing and punctuation.
    return ''.join(c for c in unicodedata.normalize('NFC',w['text']).casefold()
                   if unicodedata.category(c)[0] in 'LMN')

def clean(words):
    out=[]
    for w in words:
        try:
            text=w['text'];a=float(w['start']);b=float(w['end'])
            if not isinstance(text,str) or not text.strip() or not math.isfinite(a) or not math.isfinite(b) or b<a:continue
            out.append(dict(w,start=a,end=b))
        except (KeyError,TypeError,ValueError):continue
    return sorted(out,key=lambda w:(w['start'],w['end']))

def middle(w):return (w['start']+w['end'])/2
def same(w,v):
    # Same lexical token at the same time, not a repeated word at a new time.
    return bool(token(w)) and token(w)==token(v) and (
        abs(middle(w)-middle(v))<=.12 or (
        min(w['end'],v['end'])-max(w['start'],v['start'])>.02 and abs(middle(w)-middle(v))<=.45))

def dedup(words,previous=()):
    out=[]
    for w in clean(words):
        if any(same(w,v) for v in [*previous[-5:],*out[-3:]]):continue
        out.append(w)
    return out

def confident(w,threshold=.72):
    p=w.get('probability',0)
    return isinstance(p,(float,int)) and math.isfinite(p) and p>=threshold

def agree(w,other):
    return any(same(w,v) for v in other)

def coverage(old,new):
    if not old or not new:return False
    # Do not replace a multiword passage with a much shorter candidate, even
    # when the replacement engine reports high confidence.
    return (len(new)>=len(old) and new[0]['start']<=old[0]['start']+.38
            and new[-1]['end']>=old[-1]['end']-.38)

def fuse(draft,candidate,confirmation=(),multilingual=False):
    """Keep anchors; admit insertions/substitutions only with corroboration.
    A previously blank interval can use the alternate decoder, with confidence
    gating for Whisper. Uncertain disagreements retain the native draft."""
    d=clean(draft);c=clean(candidate);ref=clean(confirmation)
    if not c:return d
    if not d:
        return dedup([w for w in c if confident(w)] if multilingual else c)
    def strong(w):return confident(w) if multilingual else agree(w,ref)
    # Tokens at different timestamps must not anchor just because text repeats.
    # Quantized timestamps alone are not reliable; pair lexical matches with a
    # loose temporal constraint and reject distant SequenceMatcher alignments.
    sm=SequenceMatcher(None,[token(w) or '\0' for w in d],[token(w) or '\1' for w in c],autojunk=False)
    anchors=[(i+k,j+k) for i,j,n in sm.get_matching_blocks() for k in range(n)
             if abs(middle(d[i+k])-middle(c[j+k]))<=.65]
    out=[];di=ci=0
    for i,j in anchors+[(len(d),len(c))]:
        old=d[di:i];new=c[ci:j]
        if old and new and coverage(old,new) and all(confident(w,.85) if multilingual else strong(w) for w in new):
            out.extend(new)
        else:
            out.extend(old)
            # Only add evidence-backed words in a distinct uncovered interval;
            # never append an alternative spelling over existing words.
            blockers=d[max(0,di-1):min(len(d),i+1)]
            for w in new:
                if (strong(w) and all(min(w['end'],v['end'])-max(w['start'],v['start'])<=.025
                    and abs(middle(w)-middle(v))>=.12 for v in blockers)):
                    out.append(w)
        if i<len(d):out.append(d[i])  # don't overwrite confirmed wording
        di=i+1;ci=j+1
    return dedup(out)
