"""Versioned, locally reviewed alignments. A declared pair grants no text access."""
import json
import re
import time

import manuscript
import parallel_match
import parallel_clues
import source_catalog as catalog
import source_visibility as visibility
from series_source import stable
from series_workshop import check_fields, identifier
from store import Conflict, dumps


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS parallel_chapters(
        series TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
        pair TEXT NOT NULL, pair_revision INTEGER NOT NULL, first_section TEXT NOT NULL,
        second_section TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL,
        PRIMARY KEY(series,id,revision),
        FOREIGN KEY(series,pair,pair_revision) REFERENCES series_source_rules(series,id,revision)
    );
    CREATE VIEW IF NOT EXISTS current_parallel_chapters AS SELECT c.* FROM parallel_chapters c
        WHERE NOT EXISTS(SELECT 1 FROM parallel_chapters n WHERE n.series=c.series AND n.id=c.id
                         AND n.revision>c.revision);
    CREATE INDEX IF NOT EXISTS parallel_coverage ON parallel_chapters(series,pair,pair_revision);
    """)


def take(row,keys):
    if not isinstance(row,dict) or any(k not in row for k in keys):
        raise ValueError('請指定完整的版本與範圍')
    return {k:row[k] for k in keys}


def anchor(ref):
    return take(ref,visibility.WORK if 'book' in ref else visibility.REF)


def allowed(section):
    return (not section.get('placeholder') and section.get('blocks',1)>0
            and section.get('role') not in ('illustration','contents','publication'))


def readable(store,series,ref):
    if 'book' in ref:
        return visibility._target(store,series,ref)['sections']
    source,area=catalog.pinned(store,series,ref)
    if area['role'] not in visibility.TEXT_ROLES or not area['read']:
        raise Conflict('對照文字須允許本機讀取。若是翻譯正文，請選已建立的工作來配對。')
    return catalog.scope(source,area)


def pair_info(store,series,pin):
    check_fields(pin,('id','revision'))
    row=store.db.execute('''SELECT * FROM series_source_rules WHERE series=? AND id=?
        ORDER BY revision DESC LIMIT 1''',(identifier(series,'系列'),identifier(pin.get('id'),'配對'))).fetchone()
    if not row or not row['active'] or row['kind']!='pair' or row['revision']!=catalog.number(
            pin.get('revision'),'配對修訂',1,10**9):
        raise Conflict('配對已撤回或變更，請重新選擇')
    data=json.loads(row['data'])
    for side,name in (('origin','left'),('target','right')):
        ref=data[side]
        rows=catalog.interval(readable(store,series,ref),ref['first'],ref['last'])
        data[name]=[x for x in rows if allowed(x)]
    return data


def placeholder(text):
    # Only standalone, numbered editorial markers. Never remove the manuscript text.
    return bool(re.fullmatch(r'[\s（(【\[]*(?:插[圖图]|[挿插]絵)\s*[0-9０-９]{1,5}[\s）)】\]]*',text))


def blocks(store,series,ref):
    """Read only original text, never an unrelated translation or a hidden caption."""
    if 'book' in ref:
        item,section,rows=visibility._work_blocks(store,series,ref)
        doc=manuscript.current(store,item['book'])
        if doc:
            path=manuscript.original_path(store,item['book'],doc[0])
            if not path.is_file() or manuscript.checksum(path)!=doc[0]['original_sha256']:
                raise Conflict('工作原書已變更')
    else:
        _,_,rows=visibility._source_blocks(store,series,ref)
    return [b for b in rows if b.kind not in ('caption','blank','illustration','image','separator')
            and b.text.strip() and not placeholder(b.text) and not re.fullmatch(r'[\s＊*☆★◆◇─━\-•·]+',b.text)
            and b.locate(0,len(b.text))['evidence_eligible']]


def records(store,series,pair):
    return store.rows('''SELECT * FROM current_parallel_chapters
            WHERE series=? AND pair=? AND pair_revision=? ORDER BY created DESC''',
            (series,pair['id'],pair['revision']))


def conflicts(rows):
    """Quarantine only confirmed groups sharing a position in this pair revision.

    Old releases could accept overlapping confirmations. Do not choose a
    winner based on save time or mutate historical receipts on read.
    """
    owners={}
    blocked=set()
    for row in rows:
        for group in json.loads(row['data'])['groups']:
            if group['state']!='confirmed':
                continue
            for side,col in (('left','first_section'),('right','second_section')):
                for block in group[side]:
                    owner=owners.setdefault((side,row[col],block),group['id'])
                    if owner!=group['id']:
                        blocked.update((owner,group['id']))
    return blocked


def summary(store,series,pair):
    rows=records(store,series,pair)
    blocked=conflicts(rows)
    return [stats(row,blocked) for row in rows]


def blocked_for(store,series,row):
    peers=store.rows("""SELECT data,first_section,second_section FROM current_parallel_chapters
        WHERE series=? AND pair=? AND pair_revision=? AND (first_section=? OR second_section=?)""",
        (series,row['pair'],row['pair_revision'],row['first_section'],row['second_section']))
    return conflicts(peers) if len(peers)>1 else set()


def stats(record,blocked=frozenset()):
    data=json.loads(record['data'])
    groups=data['groups']
    return dict(active_ms=data.get('active_ms',0),id=record['id'],revision=record['revision'],left=record['first_section'],
                right=record['second_section'],total=len(groups),
                conflicts=sum(g['id'] in blocked for g in groups),
                **{k:sum(x['state']==k and x['id'] not in blocked for x in groups)
                   for k in ('confirmed','pending','skipped')})


def resolve(store,series,params):
    pair=params.get('pair')
    info=pair_info(store,series,pair)
    refs=[]
    for name,side in [('left','origin'),('right','target')]:
        section=visibility._chapter(info[name],params.get(name))
        refs.append(dict(anchor(info[side]),section=section['id']))
    return info,refs


def document_id(params):
    p=params['pair']
    return stable('align-1',p['id'],p['revision'],params['left'],params['right'])


def current(store,series,ident):
    return store.db.execute('SELECT * FROM current_parallel_chapters WHERE series=? AND id=?',
                            (series,identifier(ident,'對齊'))).fetchone()


def _bundle(store,series,params):
    info,refs=resolve(store,series,params)
    sides=[blocks(store,series,ref) for ref in refs]
    if any(not items for items in sides):
        raise Conflict('本節沒有可核對的正文段落，請改選相鄰章節')
    if sum(map(len,sides))>10000:
        raise Conflict('兩節合計超過一萬段，請先在整理稿中拆章')
    snapshot=stable(*(b.key for rows in sides for b in rows),*(b.text for rows in sides for b in rows))
    return info,refs,sides,snapshot


def _row(b):
    return dict(id=b.block,number=b.ordinal+1,text=b.text,kind=b.kind)


@visibility.read_scope
def preview(store,series,body):
    check_fields(body,('pair','left','right','compare_text'))
    compare=body.get('compare_text',False)
    if type(compare) is not bool or compare and ('left' in body or 'right' in body):
        raise ValueError('正文比對請指定一組章節範圍')
    with store.lock:
        if 'left' not in body and 'right' not in body:
            info=pair_info(store,series,body.get('pair'))
            if compare:
                if info['direction']!='ja-zh':
                    raise Conflict('依正文找章節適用於日文與繁中配對。')
                def read(section,side):
                    ref=dict(anchor(info[side]),section=section['id'])
                    return parallel_match.prepare(b for b in blocks(store,series,ref) if b.kind!='heading')
                proposals=parallel_clues.chapters(info['left'],info['right'],read)
            else:
                proposals=parallel_match.sections(info['left'],info['right'])
            return dict(left=info['left'],right=info['right'],direction=info['direction'],
                        proposals=proposals,compared=compare,
                        saved=summary(store,series,body['pair']))
        info,refs,sides,snapshot=_bundle(store,series,body)
        doc=document_id(body)
        row=current(store,series,doc)
        if row:
            data=json.loads(row['data'])
            if data['snapshot']!=snapshot:
                raise Conflict('段落內容已變，請重新建立配對')
            groups=data['groups']
            parallel_match.restored(*sides,groups)
            blocked=blocked_for(store,series,row)
            for group in groups:
                if group['id'] in blocked:
                    group['conflict']=True
        else:
            names=[]
            if 'book' in refs[1]:
                names=[(r['target'],r['source']) for r in store.rows(
                    'SELECT source,target FROM terms WHERE book=? AND length(source)>1 AND length(target)>1 LIMIT 120',
                    (refs[1]['book'],))]
            groups=parallel_match.suggest(*sides,info['direction'],names)
        return dict(id=doc,revision=row['revision'] if row else 0,snapshot=snapshot,
                    left=[_row(x) for x in sides[0]],right=[_row(x) for x in sides[1]],
                    groups=groups,direction=info['direction'],active_ms=data.get('active_ms',0) if row else 0)


def _groups(submitted,sides,doc,used):
    if not isinstance(submitted,list) or not 1<=len(submitted)<=sum(map(len,sides)):
        raise ValueError('段落群組數量不符')
    ids=[{b.block:i for i,b in enumerate(items)} for items in sides]
    seen=[set(),set()]
    result=[]
    for group in submitted:
        check_fields(group,('left','right','state'))
        state=group.get('state')
        if state not in ('confirmed','pending','skipped'):
            raise ValueError('對齊狀態無效')
        for i,side in enumerate(('left','right')):
            part=group.get(side)
            if not isinstance(part,list) or len(part)>40 or any(not isinstance(x,str) or x not in ids[i] for x in part):
                raise ValueError('每側限本節內的 40 個連續段落')
            order=[ids[i][x] for x in part]
            if order and order!=list(range(order[0],order[0]+len(part))):
                raise ValueError('同組段落需連續且依照原書順序')
            if seen[i].intersection(part):
                raise Conflict('同一段落不能重複對齊')
            if state=='confirmed' and (not part or used[i].intersection(part)):
                raise Conflict('缺段或已在另一節確認的段落不能再次配對')
            seen[i].update(part)
        if not group['left'] and not group['right']:
            raise ValueError('不能保留兩側皆空的群組')
        key=stable(doc,dumps(group['left']),dumps(group['right']))
        result.append(dict(group,id=key))
    if any(set(lookup)!=covered for lookup,covered in zip(ids,seen)):
        raise Conflict('每個原段都須保留。缺段請標記略過。')
    return result


def save(store,series,body):
    check_fields(body,('pair','left','right','revision','snapshot','groups','active_ms'))
    info,refs,sides,snapshot=_bundle(store,series,body)
    doc=document_id(body)
    row=current(store,series,doc)
    revision=catalog.number(body.get('revision'),'對齊修訂',0,10**9)
    if snapshot!=body.get('snapshot') or (row['revision'] if row else 0)!=revision:
        raise Conflict('對齊或原文版本已改變，請重新開啟')
    used=[set(),set()]
    for old in records(store,series,body['pair']):
        if old['id']==doc:
            continue
        for i,(k,col) in enumerate([('left','first_section'),('right','second_section')]):
            if old[col]==body[k]:
                used[i].update(x for g in json.loads(old['data'])['groups'] if g['state']=='confirmed' for x in g[k])
    groups=_groups(body.get('groups'),sides,doc,used)
    if info['direction']=='unknown' and any(g['state']=='confirmed' for g in groups):
        raise Conflict('請先確認兩側的語言版本')
    # A confirmation survives edits elsewhere in the chapter. Revocation
    # breaks the chain permanently, even when the same text is paired again.
    previous={g['id']:g.get('since',row['revision']) for g in json.loads(row['data'])['groups']
              if g['state']=='confirmed'} if row else {}
    for group in groups:
        if group['state']=='confirmed':
            group['since']=previous.get(group['id'],revision+1)
    old=json.loads(row['data']) if row else {}
    elapsed=catalog.number(body.get('active_ms',0),'核對時間',0,86400000)
    data=dict(snapshot=snapshot,groups=groups)
    if old.get('groups')!=groups:
        data['active_ms']=old.get('active_ms',0)+elapsed
        revision+=1
        store.db.execute('INSERT INTO parallel_chapters VALUES(?,?,?,?,?,?,?,?,?)',
                         (series,doc,revision,body['pair']['id'],body['pair']['revision'],body['left'],
                          body['right'],dumps(data),time.time()))
    return stats(current(store,series,doc))


def confirmed(store,series,pin,*,prior=False):
    """Historical pins may read only uninterrupted confirmations."""
    check_fields(pin,('id','revision'))
    row=current(store,series,pin.get('id'))
    rev=catalog.number(pin.get('revision'),'對齊版本',1,10**9)
    if not row or row['revision']<rev or (not prior and row['revision']!=rev):
        raise Conflict('對齊已修改或解除，請重新核對')
    data=json.loads(row['data'])
    blocked=blocked_for(store,series,row)
    groups=[dict(g,since=g.get('since',row['revision'])) for g in data['groups']
            if g['state']=='confirmed' and g['id'] not in blocked and g.get('since',row['revision'])<=rev]
    return row,data,groups


def live(store,series,pin,*,prior=False):
    """Resolve the current alignment before any downstream use."""
    row,data,groups=confirmed(store,series,pin,prior=prior)
    pair=dict(id=row['pair'],revision=row['pair_revision'])
    params=dict(pair=pair,left=row['first_section'],right=row['second_section'])
    info,refs,sides,snapshot=_bundle(store,series,params)
    if snapshot!=data['snapshot']:
        raise Conflict('對齊原文不符')
    return dict(pair=pair,refs=refs,sides=sides,direction=info['direction'],
                languages=[info[k]['language'] for k in ('origin','target')],
                groups=groups)
