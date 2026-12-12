"""Local surface-form clues, independent of model-generated name signals.

Heuristic candidates are never approved terminology or entity identity claims.
"""
import json,math,re
from collections import Counter,defaultdict
from review_context import digest

KATAKANA=re.compile(r'[ァ-ヺ][ァ-ヺー]*(?:[・＝][ァ-ヺ][ァ-ヺー]*)*')
QUOTED=re.compile(r'[『《〈]([^『』《》〈〉\r\n]{2,40})[』》〉]')

INDEX_VERSION='source_lexemes.v1'

def extract(raw):
    matches=[(m.start(),m.end(),m.group(),'katakana_surface') for m in KATAKANA.finditer(raw) if 2<=len(m.group())<=40]
    for start,end,surface,kind in list(matches):
        suffix=next((s for s in ('ちゃん','さん','くん','様','君','殿') if raw.startswith(s,end)),None)
        if suffix:matches.append((start,end+len(suffix),surface+suffix,'honorific_surface'))
    matches += [(m.start(1),m.end(1),m.group(1),'marked_phrase') for m in QUOTED.finditer(raw)
                if not re.search(r'[。！？、\s]',m.group(1))]
    return matches

def cached_extract(store,book,unit):
    from store import dumps
    store.db.execute('CREATE TABLE IF NOT EXISTS source_lexemes(book TEXT,unit TEXT,version TEXT,source_hash TEXT,view_hash TEXT,data TEXT,PRIMARY KEY(book,unit,version,source_hash,view_hash))')
    raw=unit['source_text'];key=(book,unit['unit_id'],INDEX_VERSION,unit.get('source_sha256') or '',digest(raw))
    row=store.db.execute('SELECT data FROM source_lexemes WHERE book=? AND unit=? AND version=? AND source_hash=? AND view_hash=?',key).fetchone()
    if row:return json.loads(row[0])
    value=extract(raw)
    store.db.execute('INSERT INTO source_lexemes VALUES(?,?,?,?,?,?)',(*key,dumps(value)))
    return value

def build(units,limit=30,extractor=None):
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('來源候選上限無效')
    occurrences=defaultdict(list);kinds=defaultdict(set);doc_counts=Counter();lengths=[]
    for unit in units:
        raw=unit['source_text'];lengths.append(len(raw));seen=set();view_hash=digest(raw)
        matches=extractor(unit) if extractor else extract(raw)
        for start,end,surface,kind in matches:
            key=(surface,start,end)
            if key in seen:continue
            seen.add(key);kinds[surface].add(kind)
            occurrences[surface].append({'unit_id':unit['unit_id'],'chapter':unit.get('chapter'),
                'start_cp':start,'end_cp':end,'source_sha256':unit.get('source_sha256'),'view_sha256':view_hash})
        doc_counts.update({key[0] for key in seen})
    documents=max(1,len(units));items=[]
    for surface,hits in occurrences.items():
        frequency=len(hits);df=doc_counts[surface];chapter_counts=Counter(h['chapter'] for h in hits)
        entropy=-sum((n/frequency)*math.log2(n/frequency) for n in chapter_counts.values())
        # Rank within the selected source scope; this is not a whole-book IDF.
        score=(1+math.log(frequency))*(1+math.log((documents+1)/(df+1)))
        items.append({'id':'surface:'+digest(surface),'source':surface,'origin':'source_index',
            'status':'unverified_surface','kinds':sorted(kinds[surface]),'frequency':frequency,
            'unit_frequency':df,'chapter_frequency':len(chapter_counts),'chapter_entropy':round(entropy,5),
            'tf_idf':round(score,5),'occurrence_count':frequency})
    items.sort(key=lambda r:(-r['frequency'],-r['tf_idf'],r['source']))
    selected=items[:limit]
    return {'version':'source_index.v1','scope':'selected_units','unit_count':len(units),
            'source_chars':sum(lengths),'included':len(selected),'omitted':len(items)-len(selected),
            'instruction':'這是原文字面候選，不是已核准專名。片假名可能是普通詞，標記詞可能不是名詞；由模型依上下文確認，不能僅憑詞頻收入詞庫或高亮。',
            'items':selected}, {r['id']:occurrences[r['source']] for r in selected}

def attach(snapshot,store=None,book=None):
    units=[dict(u,chapter=c['chapter'],source_text=snapshot['_sources'][u['unit_id']]['text'],
                source_sha256=snapshot['_sources'][u['unit_id']]['source_sha256'])
           for c in snapshot['draft_chapters'] for u in c['units']]
    clues,positions=build(units,extractor=(lambda unit:cached_extract(store,book,unit)) if store is not None and book else None)
    snapshot['source_name_candidates']=clues
    snapshot['_source_name_occurrences']=positions
    return clues
