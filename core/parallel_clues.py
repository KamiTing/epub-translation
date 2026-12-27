"""Non-authoritative paragraph landmarks for differently edited Japanese and Chinese chapters."""
from collections import Counter, defaultdict
from functools import lru_cache
from importlib.resources import files
from math import log
import re

from series_source import _simplify


@lru_cache(maxsize=1)
def _variants():
    # Use only unambiguous one-character lookups from our existing OpenCC data.
    # This changes the matching features, never either edition or its quotes.
    try:
        lines=files('opencc').joinpath('dictionary','JPVariants.txt').read_text(encoding='utf-8-sig')
    except (OSError,TypeError,ModuleNotFoundError):
        return {}
    table=defaultdict(set)
    for line in lines.splitlines():
        if len(line)==3 and line[1]=='\t':
            table[ord(line[2])].add(_simplify.convert(line[0]))
    return {k:next(iter(v)) for k,v in table.items() if len(v)==1}


def marks(text):
    text=text[:600]+text[-600:] if len(text)>1200 else text
    parts=re.findall(r'[\u3400-\u9fff]+|\d+',text.translate(_variants()))
    return frozenset(v for word in parts for n in (1,2) for i in range(len(word)-n+1)
                     if (v:=word[i:i+n]) not in '一二三十人何上下大中本日手私分目今前見出方')


def _choices(scores):
    best={}
    for i,options in scores.items():
        ordered=sorted(options,reverse=True)
        if len(ordered)==1 or ordered[0][0]-ordered[1][0]>=1.1:
            best[i]=ordered[0]
    return best


def landmarks(a,b):
    """Sparse, mutual matches followed by a maximum-weight increasing path.

    Restrict the postings list, even for very repetitive chapters. A word
    present throughout a scene cannot establish a location on its own.
    """
    if min(len(a),len(b))<5:
        return []
    left,right=([marks(text) for text,_ in side] for side in (a,b))
    return _matches(a,b,left,right)


def _matches(a,b,left,right):
    df=Counter(k for row in left+right for k in row)
    limit=min(36,max(6,(len(a)+len(b))//9))
    weights={k:(1.55 if len(k)>1 else 1)*min(2.6,1+log(limit/n))
             for k,n in df.items() if n<=limit}
    posts=defaultdict(list)
    for j,row in enumerate(right):
        for k in row:
            if k in weights:
                posts[k].append(j)
    forward=defaultdict(list)
    reverse=defaultdict(list)
    for i,row in enumerate(left):
        scores=Counter()
        for k in sorted(row):
            for j in posts.get(k,()):
                scores[j]+=weights[k]
        for j,strength in scores.items():
            if strength<5.5 or len(row & right[j])<3:
                continue
            normal=max(1,(len(row)*len(right[j]))**.25)
            strength=strength*3/normal
            if strength<4:
                continue
            if a[i][1]!=b[j][1]:
                strength*=.72
            forward[i].append((strength,j))
            reverse[j].append((strength,i))
    back=_choices(reverse)
    mutual=[(i,j,weight) for i,(weight,j) in sorted(_choices(forward).items())
            if j in back and back[j][1]==i]
    # Even a rare phrase can recur in a completely different event. Require
    # a second, independently matched paragraph close by on both sides.
    supported=set()
    for k,(i,j,_) in enumerate(mutual):
        for x,y,_ in mutual[k+1:k+21]:
            if x-i>20:
                break
            if 0<y-j<=20 and abs((x-i)-(y-j))<=max(3,min(x-i,y-j)//2):
                supported.update((i,x))
    # Fenwick tree on right-side positions. One winning link per left position.
    tree=[(0,None)]*(len(b)+1)
    def previous(pos):
        best=(0,None)
        while pos:
            if tree[pos][0]>best[0]:
                best=tree[pos]
            pos-=pos&-pos
        return best
    for i,j,weight in mutual:
        if i not in supported:
            continue
        score,link=previous(j)
        pos=j+1
        val=(score+weight,(i,j,link))
        while pos<len(tree):
            if val[0]>tree[pos][0]:
                tree[pos]=val
            pos+=pos&-pos
    path=[]
    _,last=previous(len(b))
    while last:
        i,j,last=last
        path.append((i,j))
    return path[::-1]


def chapters(left,right,read):
    """Rank by independent nearby matches. Never create confirmations here."""
    def features(section,side):
        lines=read(section,side)
        return lines,[marks(text) for text,_ in lines]
    targets=[features(section,'target') for section in right]
    result=[]
    for origin in left:
        a,ma=features(origin,'origin')
        found=[]
        for i,(b,mb) in enumerate(targets):
            if min(len(a),len(b))<5:
                continue
            matches=_matches(a,b,ma,mb)
            # In long chapters a handful of common motifs occurs by chance.
            # Prefer an empty list to stretching them across a whole edition.
            if len(matches)>=3 and len(matches)*30>=min(len(a),len(b)):
                found.append((len(matches),i))
        options=[dict(section=right[i]['id'],reason=f'正文有 {n} 處相近，待核對')
                 for n,i in sorted(found,key=lambda p:-p[0])[:4]]
        result.append(dict(section=origin['id'],options=options))
    return result
