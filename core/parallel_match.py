"""C02. Local, non-authoritative section and paragraph suggestions.

Exact anchors must be unique on both sides and increasing. A banded dynamic
program fills the gaps. Uncertain or reordered text stays available to editors.
No model, glossary writes, or permission decisions in this module.
"""
from bisect import bisect_left
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
import re

import chapter_labels
import parallel_clues
from series_source import _simplify, normalized


def clean(text):
    return re.sub(r'[\W_]+', '', _simplify.convert(normalized(text)))


def label(text):
    # Punctuation removal must come after extracting the author's literal mark.
    without_volume = re.sub(r'^第?\s*[一二三四五六七八九十百零〇\d]+\s*[卷捲巻]\s*', '', text.strip())
    marker = chapter_labels.split(without_volume)
    if marker:
        return marker.key + ' ' + clean(marker.name), marker.key
    text = re.sub(r'^第?[一二三四五六七八九十百零〇\d]+[卷捲巻]', '', clean(text))
    m = re.match(r'^(?:第)?([0-9一二三四五六七八九十零〇]+)[章节話话]', text)
    tag = m[1] if m else next((x for x in ('序章','终章','幕间','后记','尾声','あとがき') if text.startswith(x)), '')
    return text, {'尾声':'终章', 'あとがき':'后记'}.get(tag, tag)


def sections(left, right):
    """Rank, never select, including short stories in a different order."""
    labels = [label(c['title']) for c in right]
    result = []
    for i, origin in enumerate(left):
        text, tag = label(origin['title'])
        options = []
        for j, (title, other) in enumerate(labels):
            if tag and other and tag != other:
                continue
            match = bool(tag and tag == other)
            score = SequenceMatcher(None, text[:150], title[:150], autojunk=False).ratio() if text and title else 0
            a, b = origin.get('blocks', 0), right[j].get('blocks', 0)
            length = min(a,b)/max(a,b,1)
            reason = '章名相同' if score == 1 else '章次相符' if match else '章名近似'
            if score < .48 and not match:
                if length < .85 or abs(i-j) > 1:
                    continue
                reason = '篇幅與順序接近，須查證'
            weight = max(score, .76*match) + .15*length + .03/(1+abs(i-j))
            options.append((weight, dict(section=right[j]['id'], reason=reason)))
        options.sort(key=lambda p:p[0],reverse=True)
        result.append(dict(section=origin['id'], options=[row for _,row in options[:3]]))
    return result


def anchors(a,b):
    """Longest increasing subsequence of unique sentences."""
    ca,cb=Counter(a),Counter(b)
    positions={x:i for i,x in enumerate(b) if cb[x]==1}
    piles, ends, links = [], [], {}
    for i, text in enumerate(a):
        if len(text)<6 or ca[text]!=1 or text not in positions:
            continue
        j=positions[text]
        k=bisect_left(piles,j)
        links[i]=(ends[k-1] if k else None,j)
        piles[k:k+1]=[j]
        ends[k:k+1]=[i]
    result=[]
    i=ends[-1] if ends else None
    while i is not None:
        prev,j=links[i]
        result.append((i,j))
        i=prev
    return result[::-1]


def _window(A,B,ja,names):
    n,m=len(A),len(B)
    if not n or not m:
        for i in range(n+m):
            yield int(bool(n)),int(bool(m)),'單邊缺段'
        return

    @lru_cache(maxsize=1536)
    def feature(side,i,k):
        values=(A if side else B)[i-k:i]
        text=''.join(x[0] for x in values)
        sample=text if len(text)<=1200 else text[:600]+text[-600:]
        grams=frozenset(sample[t:t+2] for t in range(len(sample)-1))
        return (text,grams,frozenset(re.findall(r'\d+',text)),values[0][1],
                frozenset(j for j,(a,b) in enumerate(names) if (a if side else b) in text))

    def distance(i,j,l,r):
        x,a,s,dx,nx=feature(True,i,l)
        y,b,t,dy,ny=feature(False,j,r)
        split=l+r-2
        if x and x==y:
            return .04*split,'拆合後相符' if split else '文字相符'
        overlap=2*len(a & b)/max(1,len(a)+len(b))
        ratio=min(len(x),len(y))/max(1,len(x),len(y))
        evidence=bool((s & t) or (nx & ny))
        cost=(1-ratio)*(.92 if ja else .65)+(1-overlap)*(.37 if ja else .92)
        cost+=.48*(dx!=dy)+.48*bool(s and t and s!=t)+.82*split-.22*evidence
        reason='名稱或數字相符' if evidence else '文字近似' if overlap>=.6 else '依篇幅推估，須查證'
        return max(.02,cost),reason

    # Keep only the last three score rows. The traceback stores no book text.
    width=min(max(n,m),max(24, min(64, max(n,m)//10)))
    rows={};back={}
    for i in range(n+1):
        center=round(i*m/n)
        start=max(0,center-width) if i<n else min(max(0,center-width),round((n-1)*m/n))
        stop=min(m,center+width+max(1,m//n))
        row=rows[i]={}
        for j in range(start,stop+1):
            if i==j==0:
                row[j]=0
                continue
            best=float('inf')
            for l,r in ((1,1),(1,0),(0,1),(1,2),(2,1),(1,3),(3,1)):
                prev=rows.get(i-l,{}).get(j-r)
                if prev is None or prev>=best:
                    continue
                d,why=distance(i,j,l,r) if l*r else (.72,'單邊缺段')
                if prev+d<best:
                    best=prev+d
                    back[i,j]=(l,r,why)
            if best<float('inf'):
                row[j]=best
        rows.pop(i-3,None)
    i,j=n,m
    trace=[]
    while i or j:
        l,r,why=back[i,j]
        trace.append((l,r,why))
        i-=l
        j-=r
    yield from reversed(trace)


def prepare(items):
    return [(clean(x.text) or normalized(x.text),x.text.lstrip().startswith(('「','『','“','"'))) for x in items]


def restored(left,right,groups):
    # Recompute eligibility for a bulk confirmation. Never trust client labels
    # or the previous order after manual exchanges.
    a,b=prepare(left),prepare(right)
    exact={(left[i].block,right[j].block) for i,j in anchors([x[0] for x in a],[x[0] for x in b])}
    for group in groups:
        x,y=group['left'],group['right']
        if len(x)==len(y)==1 and (x[0],y[0]) in exact:
            group['reason']='雙側唯一原句'
        elif not x or not y:
            group['reason']='單邊缺段'


def _nearby(a,b,names):
    """Align outwards from a known end. Do not stretch one chapter across a whole volume."""
    if not a or not b:
        yield from _window(a,b,True,names)
        return
    n=min(len(a),len(b))
    limit=max(8,n+n//3)
    if len(a)>limit:
        yield from _window(a[:-limit],[],True,names)
    if len(b)>limit:
        yield from _window([],b[:-limit],True,names)
    yield from _window(a[-limit:],b[-limit:],True,names)


def suggest(left,right,direction,names=()):
    a,b=prepare(left),prepare(right)
    names=[(clean(x),clean(y)) for x,y in names if clean(x) and clean(y)]
    fixed=anchors([x[0] for x in a],[x[0] for x in b])
    result=[]
    i=j=0
    def add(l,r,reason):
        nonlocal i,j
        result.append(dict(left=[x.block for x in left[i:i+l]],right=[x.block for x in right[j:j+r]],
                           state='pending',reason=reason))
        i+=l
        j+=r
    for x,y in fixed+[(len(a),len(b))]:
        extra=[]
        if direction=='ja-zh':
            # A web chapter can cover only the middle of a printed chapter.
            # Re-centre the narrow DP band using unconfirmed, local landmarks.
            ia,ib=i,j
            extra=parallel_clues.landmarks(a[i:x],b[j:y])
            for va,vb in extra:
                for l,r,why in _nearby(a[i:ia+va],b[j:ib+vb],names):
                    add(l,r,why)
                add(1,1,'少見漢字相符，須核對')
        if extra and x==len(a):
            tail=reversed(list(_nearby(a[i:x][::-1],b[j:y][::-1],names)))
        else:
            tail=_window(a[i:x],b[j:y],direction=='ja-zh',names)
        for l,r,why in tail:
            add(l,r,why)
        if x<len(a):
            add(1,1,'雙側唯一原句')
    return result
