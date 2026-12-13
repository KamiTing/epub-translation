"""Offline routing signals on the visible paragraphs, independent of work units.

Evidence coordinates count non-empty paragraphs in reading order and Unicode
code points in their marker-free text. No excerpts are stored in job settings.
"""
import re

from segmentation import plain

VERSION = 3
# A paragraph can be a whole web chapter. Scan every kana-free run, including
# runs between Japanese sentences and runs crossing an arbitrary window edge.
RUN = re.compile(r'[^\u3041-\u3096\u30a1-\u30fa\uff66-\uff9f]+')
HAN = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff]')
# Japanese titles and skill lists also use long runs of variant Han characters.
# Look for grammatical evidence within the run, not the chapter's global ratio.
GRAMMAR = re.compile(r'[的了嗎吗們们這这個个說说還还著着從从與与對对讓让會会她它裡里沒没在就他你我不去來来到]')
# 誰, 還 and 没 occur frequently in Japanese (e.g. 帰還, 出没). They do not
# independently establish a language switch.
CHINESE = re.compile(r'[嗎吗們们這这說说讓让她它裡沒你妳还哪麼么谁怎呢吧啊]|'
                     r'如果|似乎|因為|因为|但是|不過|不过|已經|已经|可以|之後|之后|然後|然后|回到|走向|了一|的是|什麼|什么')
CONTIGUOUS = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff]{16}')
SENTENCE = re.compile(r'[^。！？!?\r\n]+')
KANA = re.compile(r'[\u3041-\u3096\u30a1-\u30fa\uff66-\uff9f]')


def measure(text):
    """Per-block counts and first local offsets. No source text or model input."""
    from series_source import variant
    kana = len(KANA.findall(text))
    han = len(HAN.findall(text))
    simple_total = trad_total = 0
    variants = set()
    evidence = {}
    first_kana = KANA.search(text)
    if first_kana:
        evidence['ja'] = max(0,first_kana.start()-8)
    for run in RUN.finditer(text):
        if kana and len(run[0])<2:
            continue
        for sentence in SENTENCE.finditer(run[0]):
            value=sentence[0]
            chars=HAN.findall(value)
            if not chars:
                continue
            # Count once, even when evidence windows overlap. Large paragraphs
            # without punctuation cannot dilute a switch at the 64-char edge.
            if not kana or len(chars)>=4:
                for c in chars:
                    simple,trad=variant(c)
                    simple_total+=simple
                    trad_total+=trad
            for start in range(0,len(value),64):
                window=value[start:start+96]
                if start and len(window)<=32:
                    break
                local_han=HAN.findall(window)
                n=len(local_han)
                if n<2:
                    continue
                clues=CHINESE.findall(window)
                if n<4 and len(clues)<2:
                    continue
                simple,trad=map(sum,zip(*(variant(c) for c in local_han)))
                pos=run.start()+sentence.start()+start
                if not kana and max(simple,trad)>=2:
                    evidence.setdefault('fragment',pos)
                grammar=set(GRAMMAR.findall(window))
                strong=(len(clues)>=2 or
                        clues and (n>=9 or max(simple,trad)>=2 or len(grammar)>=2) or
                        n>=7 and len(grammar)>=3 or n>=9 and '，' in window and len(grammar)>=2 or
                        n>=16 and CONTIGUOUS.search(window) and max(simple,trad)>=3)
                if not strong:
                    continue
                label='zh-Hans' if simple>trad else 'zh-Hant' if trad>simple else 'zh'
                if max(simple,trad)>=3 and min(simple,trad)*2<max(simple,trad):
                    variants.add(label)
                evidence.setdefault(label,pos)
                if min(simple,trad)>=4 and min(simple,trad)>.53*max(simple,trad):
                    evidence.setdefault('mixed',pos)
    return dict(version=VERSION,kana=kana,han=han,simple=simple_total,trad=trad_total,
                variants=sorted(variants),offsets=evidence)


def combine(records):
    """Aggregate only the visible rows, retaining bounded evidence for the UI."""
    evidence = {}
    more = []
    variants = set()
    kana_total = han_total = simple_total = trad_total = count = 0
    first_kana = None
    for count,row in enumerate(records,1):
        kana_total += row['kana']
        han_total += row['han']
        simple_total += row['simple']
        trad_total += row['trad']
        variants.update(row['variants'])
        for label,pos in row['offsets'].items():
            if label=='ja':
                first_kana=first_kana or (count,pos)
                if row['kana']<4:
                    continue
            if label not in evidence:
                evidence[label]=(count,pos)
            elif (label not in ('ja','fragment') and len(more)<4
                  and (not more or more[-1][0]!=count)):
                more.append([count,pos,label])
    if kana_total>=8 and first_kana:
        evidence.setdefault('ja',first_kana)
    chinese = any(k in evidence for k in ('zh-Hans','zh-Hant','zh','mixed'))
    most = max(simple_total,trad_total)
    competing = min(simple_total,trad_total)
    if ('ja' in evidence and chinese or 'mixed' in evidence or
            'zh-Hans' in variants and 'zh-Hant' in variants):
        label,confidence='mixed','low'
    elif kana_total>=8 and kana_total>=.14*(han_total+kana_total):
        label,confidence='ja','high'
    elif most>=3:
        label='zh-Hans' if simple_total>trad_total else 'zh-Hant'
        confidence='high' if most>=8 and 'ja' not in evidence else 'low'
        if competing>=4 and competing>.53*most:
            label,confidence='mixed','low'
    else:
        label,confidence='und','low'
    hits=[[n,offset,k] for k,(n,offset) in evidence.items() if k!='fragment']
    if label=='mixed':
        hits.extend(more)
    if not hits and count:
        hits=[[*evidence.get('fragment',(1,0)),label]]
    return dict(version=VERSION,detected=label,confidence=confidence,paragraphs=count,
                hits=sorted(hits[:8]))


def scan(paragraphs):
    return combine(measure(plain(value)) for value in paragraphs)


def excerpts(paragraphs, hits, limit=100):
    by_number = {}
    for n, offset, label in hits:
        by_number.setdefault(n, []).append((offset,label))
    for n, value in enumerate(paragraphs,1):
        if n not in by_number:
            continue
        text = plain(value)
        for offset,label in by_number.pop(n):
            yield dict(paragraph=n, offset=offset, language=label,
                       text=text[offset:offset+limit].strip())
        if not by_number:
            break
